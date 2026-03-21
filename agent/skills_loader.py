from __future__ import annotations

from pathlib import Path

# Default: skills/ lives next to the agent/ package
_DEFAULT_SKILLS_DIR = Path(__file__).parent.parent / "skills"


def _parse_frontmatter(text: str) -> dict[str, str]:
    """Parse simple key: value YAML frontmatter between --- delimiters."""
    if not text.startswith("---"):
        return {}
    end = text.find("---", 3)
    if end == -1:
        return {}
    meta: dict[str, str] = {}
    for line in text[3:end].strip().splitlines():
        if ":" in line:
            key, _, value = line.partition(":")
            meta[key.strip()] = value.strip()
    return meta


def _strip_frontmatter(text: str) -> str:
    """Return the body of a SKILL.md after the frontmatter block."""
    if not text.startswith("---"):
        return text
    end = text.find("---", 3)
    if end == -1:
        return text
    return text[end + 3:].strip()


def load_skills_index(skills_dir: Path | None = None) -> list[dict]:
    """Return [{name, description, path}] for each valid SKILL.md found."""
    directory = skills_dir or _DEFAULT_SKILLS_DIR
    if not directory.is_dir():
        return []
    skills = []
    for skill_md in sorted(directory.rglob("SKILL.md")):
        try:
            text = skill_md.read_text(encoding="utf-8")
            meta = _parse_frontmatter(text)
            if meta.get("name"):
                skills.append(
                    {
                        "name": meta["name"],
                        "description": meta.get("description", ""),
                        "path": skill_md,
                    }
                )
        except OSError:
            continue
    return skills


def load_skill_body(skill_name: str, skills_dir: Path | None = None) -> str | None:
    """Return the full body of a named skill, or None if not found."""
    for skill in load_skills_index(skills_dir):
        if skill["name"] == skill_name:
            try:
                text = skill["path"].read_text(encoding="utf-8")
                return _strip_frontmatter(text)
            except OSError:
                return None
    return None


def build_skills_prompt_addendum(skills_dir: Path | None = None) -> str:
    """Build a brief skills index to append to the system prompt."""
    skills = load_skills_index(skills_dir)
    if not skills:
        return ""
    lines = [
        "\n# Available Skills",
        "Use /mode <name> in the CLI to activate a skill's instructions:\n",
    ]
    for skill in skills:
        lines.append(f"- **{skill['name']}**: {skill['description']}")
    return "\n".join(lines)
