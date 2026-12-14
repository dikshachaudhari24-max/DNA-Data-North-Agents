"""Describe build capabilities independently from desktop accessibility."""

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class BuildPolicy:
    name: str
    custom_steps: str

    def describe(self, facts: dict[str, Any]) -> dict[str, Any]:
        risks = facts.get("build_risks", [])
        return {
            "build_system": self.name,
            "shadow_build": "BLOCKED",
            "reason": ("Custom commands detected. " if risks else "")
            + self.custom_steps
            + " cannot be confined to a shadow directory.",
            "kit": "Unverified. MinGW/MSVC kit selection cannot be established from source.",
        }


POLICIES = {
    item.name: item
    for item in (
        BuildPolicy("qmake", "qmake includes, features and build commands"),
        BuildPolicy("CMake", "CMake configuration scripts and build commands"),
    )
}


def build_capabilities(facts: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        POLICIES[name].describe(facts)
        for name in facts.get("build_systems", [])
        if name in POLICIES
    ]
