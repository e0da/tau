from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:

    class BuildHookInterface:
        root: str
else:
    from hatchling.builders.hooks.plugin.interface import BuildHookInterface


class CustomBuildHook(BuildHookInterface):
    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        del version
        repo_schema = Path(self.root).parent / "schemas" / "assurance.cue"
        if repo_schema.is_file():
            build_data["force_include"][str(repo_schema)] = "tau/_schemas/assurance.cue"

        spells_dir = Path(self.root).parent / "models" / "spells"
        if spells_dir.is_dir():
            for spell_file in sorted(spells_dir.glob("*.qnt")):
                build_data["force_include"][str(spell_file)] = (
                    f"tau/_quint_spells/{spell_file.name}"
                )
