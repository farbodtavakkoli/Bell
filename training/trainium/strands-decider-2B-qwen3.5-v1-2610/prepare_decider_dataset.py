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
"""Create the synthetic training fixture or audit a choice-format JSONL file."""

import argparse
import json
from pathlib import Path

from decider_recipe_utils import load_rows, require

OPTIONS = [
    ["doc_direct", "Original document text or a direct document excerpt."],
    ["key_facts", "A list of extracted key facts, possibly with explanations."],
    [
        "extractive_summary",
        "A summary composed of quotations or extracts from a passage.",
    ],
    ["detailed_summary", "A detailed synthesized or conceptual summary of a document."],
]


def example(text, label):
    return dict(
        kind="choice",
        state=text,
        instructions="Which document representation best describes this text?",
        options=OPTIONS,
        label=label,
        task="document_representation",
    )


def main(args):
    if args.mode == "audit":
        rows = load_rows(args.source)
        print(
            json.dumps(
                dict(
                    rows=len(rows),
                    classes=sorted({r["options"][r["label"]][0] for r in rows}),
                )
            )
        )
        return
    require(args.output is not None, "--output is required")
    if args.mode == "synthetic":
        texts = [
            (
                "The garden gate opens at sunrise. Visitors follow the marked path to the greenhouse.",
                0,
            ),
            (
                "Facts: the garden opens at sunrise; visitors use a marked path; the greenhouse is accessible.",
                1,
            ),
            ('Selected passage: "The garden gate opens at sunrise."', 2),
            (
                "The passage describes a predictable morning opening routine and a clear route for visitors, "
                "emphasizing orderly access to the greenhouse.",
                3,
            ),
            ("The library loans three books to each member for fourteen days.", 0),
            ("Key facts: three books per member; loan duration is fourteen days.", 1),
            ('Excerpt: "The library loans three books" and "for fourteen days."', 2),
            (
                "The library policy combines a modest borrowing limit with a two-week period, "
                "balancing reader access and circulation.",
                3,
            ),
            ("A blue sign marks the bicycle parking area beside the station.", 0),
            ("Facts: bicycle parking is beside the station; its sign is blue.", 1),
        ]
        rows = [example(*x) for x in texts]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as out:
        out.write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    load_rows(args.output)
    print(json.dumps(dict(rows=len(rows), source=args.mode, quality_evaluation=False)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["synthetic", "audit"])
    parser.add_argument("--output", type=Path)
    parser.add_argument("--source", type=Path, help="JSONL file to check (audit)")
    args = parser.parse_args()
    if args.mode == "audit" and args.source is None:
        parser.error("audit requires --source")
    main(args)
