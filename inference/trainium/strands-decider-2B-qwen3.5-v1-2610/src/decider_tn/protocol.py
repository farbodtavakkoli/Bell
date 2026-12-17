# Copyright 2026 Amazon.com, Inc. or its affiliates. All Rights Reserved.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""Strict public choice contract and pinned upstream prompt rendering."""
from strands_decider.prompting import (
    fit_window, option_token_index, render_question, render_state,
)
from strands_decider.schema import ChoiceQuestion


class RequestError(ValueError):
    """Invalid client input. The message is fixed text written here, so it is safe to return to clients."""


def validate_payload(payload):
    if not isinstance(payload, dict) or set(payload) != {"questions"}:
        raise RequestError("Expected only a questions field; only text choice is supported")
    questions = payload["questions"]
    if not isinstance(questions, list) or not 1 <= len(questions) <= 8:
        raise RequestError("Expected 1–8 questions")
    for question in questions:
        if not isinstance(question, dict):
            raise RequestError("Each question must be an object")
        if set(question) - {"state", "instructions", "options", "kind"}:
            raise RequestError("Unsupported question fields")
        if question.get("kind", "choice") != "choice":
            raise RequestError("Only text choice questions are supported")
        if any(not isinstance(question.get(k), str) for k in ("state", "instructions")):
            raise RequestError("state and instructions must be strings")
        options = question.get("options")
        if not isinstance(options, dict) or not 2 <= len(options) <= 24:
            raise RequestError("Expected 2–24 named options")
        if any(not isinstance(k, str) or not k or not isinstance(v, str)
               for k, v in options.items()):
            raise RequestError("Option names must be nonempty strings; descriptions must be strings")
    return questions


def encode_question(tokenizer, question, context=4096):
    """Use one tokenizer from one worker: fit_window mutates tokenizer settings."""
    try:
        rendered = render_question(ChoiceQuestion(
            instructions=question["instructions"], criteria=question["options"]
        ))
        state_ids, question_ids, offsets = fit_window(
            tokenizer.backend_tokenizer, render_state(question["state"]),
            [rendered.text], context,
        )
    except ValueError as e:  # upstream text is not ours to echo; keep it chained for server logs
        raise RequestError(f"Question cannot be formatted within the {context}-token context") from e
    ids = state_ids + question_ids[0]
    indices = option_token_index(offsets[0], rendered.option_spans, 0)
    indices = [len(state_ids) + index for index in indices]
    if not 1 <= len(ids) <= context:
        raise RequestError("Formatted question exceeds supported context")
    if len(indices) != len(question["options"]) or len(set(indices)) != len(indices):
        raise RequestError("Option positions are not distinct")
    if any(not 0 <= index < len(ids) for index in indices):
        raise RequestError("Invalid formatted option positions")
    return ids, indices
