import json
from functools import lru_cache
from hashlib import sha256
from typing import Literal

from app.qualification.schema import PACK, schema_text

Variant = Literal["A", "B"]
FILES = ("A.txt", "B.txt", "repair.txt", "qualification.schema.json")


def checksum(content: str) -> str:
    return sha256(content.encode("utf-8")).hexdigest()


@lru_cache(maxsize=3)
def system_prompt(variant: Variant, repair: bool = False) -> str:
    if variant not in ("A", "B"):
        raise ValueError("Expected prompt variant A or B")
    file = "repair.txt" if repair else f"{variant}.txt"
    text = (PACK / file).read_text(encoding="utf-8").strip()
    schema = json.dumps(json.loads(schema_text()), separators=(",", ":"))
    return f"{text}\n\nJSON Schema:\n{schema}"


def manifest() -> dict[str, str]:
    return {file: checksum((PACK / file).read_text(encoding="utf-8")) for file in FILES}


if __name__ == "__main__":
    (PACK / "qualification.schema.json").write_text(
        schema_text(), encoding="utf-8", newline="\n"
    )
    (PACK / "checksums.json").write_text(
        json.dumps(manifest(), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
