"""The only module that talks to the Anthropic API.

- Scoring: Haiku + structured output (`messages.parse` with the JobEvaluation Pydantic model).
- Letters: Sonnet, with server-side refusal fallback enabled.
The resume sits in the system prompt with cache_control, so repeated calls in one scan reuse it.
"""

import logging
from typing import Protocol

import anthropic

from ..models import JobEvaluation, JobPosting, Language
from . import prompts

log = logging.getLogger(__name__)

FALLBACK_BETA = "server-side-fallback-2026-07-01"


class LLMError(Exception):
    pass


class LLM(Protocol):
    async def evaluate(self, job: JobPosting, resume: str) -> JobEvaluation: ...
    async def write_letter(self, job: JobPosting, resume: str, evaluation: JobEvaluation,
                           lang: Language) -> str: ...
    async def shorten_letter(self, letter: str, resume: str, lang: Language) -> str: ...


def _system(template: str, resume: str) -> list[dict]:
    return [{"type": "text", "text": template.format(resume=resume),
             "cache_control": {"type": "ephemeral"}}]


def _text_of(response) -> str:
    if response.stop_reason == "refusal":
        raise LLMError("Claude отказался обрабатывать этот запрос")
    text = "".join(block.text for block in response.content if block.type == "text").strip()
    if not text:
        raise LLMError(f"empty response (stop_reason={response.stop_reason})")
    return text


class ClaudeService:
    def __init__(self, api_key: str, haiku_model: str, sonnet_model: str,
                 client: anthropic.AsyncAnthropic | None = None):
        self.client = client or anthropic.AsyncAnthropic(api_key=api_key or None)
        self.haiku_model = haiku_model
        self.sonnet_model = sonnet_model

    async def evaluate(self, job: JobPosting, resume: str) -> JobEvaluation:
        try:
            response = await self.client.messages.parse(
                model=self.haiku_model,
                max_tokens=4000,
                system=_system(prompts.SCORING_SYSTEM, resume),
                messages=[{"role": "user", "content": prompts.scoring_user_prompt(
                    job.title, job.company, job.location, job.description_text)}],
                output_format=JobEvaluation,
                output_config={"effort": "low"},
            )
        except anthropic.APIError as exc:
            raise LLMError(f"scoring failed: {exc}") from exc
        if response.stop_reason == "refusal" or response.parsed_output is None:
            raise LLMError(f"no evaluation (stop_reason={response.stop_reason})")
        return response.parsed_output

    async def _sonnet(self, resume: str, user_prompt: str) -> str:
        try:
            response = await self.client.beta.messages.create(
                model=self.sonnet_model,
                max_tokens=8000,
                betas=[FALLBACK_BETA],
                fallbacks="default",
                system=_system(prompts.LETTER_SYSTEM, resume),
                messages=[{"role": "user", "content": user_prompt}],
                output_config={"effort": "medium"},
            )
        except anthropic.APIError as exc:
            raise LLMError(f"letter generation failed: {exc}") from exc
        return _text_of(response)

    async def write_letter(self, job: JobPosting, resume: str, evaluation: JobEvaluation,
                           lang: Language) -> str:
        return await self._sonnet(resume, prompts.letter_user_prompt(
            job.title, job.company, job.description_text, lang,
            evaluation.matching_skills, evaluation.missing_skills))

    async def shorten_letter(self, letter: str, resume: str, lang: Language) -> str:
        return await self._sonnet(resume, prompts.shorten_user_prompt(letter, lang))
