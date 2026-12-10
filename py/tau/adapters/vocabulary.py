"""Default loader for the vocabulary registry: `cue export` of schemas/vocabulary.cue."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from tau.domain.vocabulary import Vocabulary, vocabulary_from


def load_vocabulary(registry: Path) -> Vocabulary:
    exported = subprocess.run(
        ["cue", "export", str(registry), "-e", "vocabulary", "--out", "json"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return vocabulary_from(json.loads(exported))
