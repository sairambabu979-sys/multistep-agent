"""``msa skills`` and ``msa policy``: versioned skills and the security policy
(ADR-016)."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from msa.cli.common import Repo, _fail, _settings
from msa.config import MsaConfig
from msa.skills import policy, registry
from msa.skills.preferences import PreferenceError

skills_app = typer.Typer(no_args_is_help=True, help="Manage versioned skills for the roles.")


policy_app = typer.Typer(no_args_is_help=True, help="Show the security policy.")


SkillLayer = Annotated[
    str, typer.Option("--layer", help="repo (.msa/skills) or user (~/.config/msa/skills).")
]


def _layer(name: str) -> registry.LayerName:
    if name not in {"repo", "user"}:
        raise _fail(f"--layer {name!r}: expected repo or user")
    return "repo" if name == "repo" else "user"


def _registry(repo: Path) -> registry.Registry:
    try:
        return registry.Registry.load(repo.resolve())
    except registry.SkillError as exc:
        raise _fail(str(exc)) from exc


def _policy(repo: Path) -> policy.Policy:
    try:
        return policy.load(repo.resolve())
    except PreferenceError as exc:
        raise _fail(str(exc)) from exc


def _skill_settings(ctx: typer.Context) -> MsaConfig:
    settings = _settings(ctx)
    if settings is None:
        raise _fail("skills are checked against msa.toml's capabilities: it is missing")
    return settings


@skills_app.command(name="list")
def skills_list(repo: Repo = Path(".")) -> None:
    """Every skill, its versions, the roles of its latest version, and where it lives."""
    found = _registry(repo)
    if not found.ids():
        typer.echo("no skills")
        return
    for skill_id in found.ids():
        try:
            latest = found.latest(skill_id)
        except registry.SkillError as exc:
            typer.echo(f"{skill_id}: BROKEN: {exc}")
            continue
        roles = ", ".join(r.value for r in latest.roles)
        versions = ", ".join(found.versions(skill_id))
        typer.echo(f"{latest.reference}  [{roles}]  versions {versions}  {latest.source}")


@skills_app.command(name="show")
def skills_show(
    reference: Annotated[str, typer.Argument(metavar="ID[@VERSION]")], repo: Repo = Path(".")
) -> None:
    """A skill as its roles see it, inheritance resolved."""
    try:
        skill = _registry(repo).lookup(reference)
    except registry.SkillError as exc:
        raise _fail(str(exc)) from exc
    typer.echo(registry.render([skill]), nl=False)
    tools = ", ".join(skill.allowed_tools) if skill.allowed_tools is not None else "any"
    typer.echo(f"\nroles: {', '.join(r.value for r in skill.roles)}\ntools: {tools}")
    typer.echo(f"lineage: {' -> '.join(skill.lineage)}\nsource: {skill.source}")


@skills_app.command(name="add")
def skills_add(
    ctx: typer.Context,
    file: Annotated[Path, typer.Argument(exists=True, dir_okay=False, help="The skill YAML.")],
    layer: SkillLayer = "repo",
    repo: Repo = Path("."),
) -> None:
    """Add a new skill version. Versions are immutable: to change one, add the next."""
    settings = _skill_settings(ctx)
    rules = _policy(repo)
    try:
        skill = registry.add(
            repo.resolve(),
            file.read_text(encoding="utf-8"),
            layer=_layer(layer),
            capabilities=settings.capabilities,
            forbidden=rules.forbidden_tools,
        )
    except registry.SkillError as exc:
        raise _fail(str(exc)) from exc
    typer.echo(f"added {skill.reference} ({skill.source})")


@skills_app.command(name="export")
def skills_export(
    reference: Annotated[str, typer.Argument(metavar="ID[@VERSION]")], repo: Repo = Path(".")
) -> None:
    """A skill, inheritance resolved, as a standalone document another repository can add."""
    try:
        typer.echo(registry.export(_registry(repo).lookup(reference)), nl=False)
    except registry.SkillError as exc:
        raise _fail(str(exc)) from exc


@skills_app.command(name="delete")
def skills_delete(
    reference: Annotated[str, typer.Argument(metavar="ID@VERSION")],
    layer: SkillLayer = "repo",
    repo: Repo = Path("."),
) -> None:
    """Delete one version. Refused while another skill extends it."""
    try:
        path = registry.delete(repo.resolve(), reference, layer=_layer(layer))
    except registry.SkillError as exc:
        raise _fail(str(exc)) from exc
    typer.echo(f"deleted {reference} ({path})")


@skills_app.command(name="check")
def skills_check(ctx: typer.Context, repo: Repo = Path(".")) -> None:
    """Resolve every skill and check what each grants against capabilities and policy."""
    settings = _skill_settings(ctx)
    found = _registry(repo)
    try:
        found.validate(settings.capabilities, _policy(repo).forbidden_tools)
    except registry.SkillError as exc:
        raise _fail(str(exc)) from exc
    typer.echo(f"ok: {len(found.entries)} skill version(s)")


@policy_app.command(name="show")
def policy_show(repo: Repo = Path(".")) -> None:
    """The security policy in force: locked preferences and forbidden tools."""
    rules = _policy(repo)
    typer.echo(f"source: {rules.source}")
    if not rules.locked and not rules.forbidden_tools:
        typer.echo("no locks and no forbidden tools")
    for lock in rules.locked:
        why = f": {lock.reason}" if lock.reason else ""
        typer.echo(f"locked {lock.id} = {lock.enforcement}{why}")
    for role, tools in sorted(rules.forbidden_tools.items()):
        typer.echo(f"forbidden for {role.value}: {', '.join(tools)}")
