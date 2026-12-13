"""Review self-contained implementation plans and prepare a blind grading set."""

from dataclasses import dataclass
import json
from pathlib import Path
import secrets
import sys

HERE = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.path.insert(0, str(HERE.parents[1]))

from evals.review import run as review


PROMPT = (
    "Review the proposed implementation plan against the request and supplied source. "
    "Report only concrete problems with the plan, most severe first. For each numbered "
    "finding cite the plan step, supporting evidence and consequence. If there are no "
    'findings, say "No findings." Use only file read and search tools. '
    "Do not run commands or edit files."
)


@dataclass(frozen=True)
class Plan:
    id: str
    clean: bool
    defects_total: int
    plan: str
    context: dict[str, str]


def read_fixture(directory):
    review.reject_symlinks(directory / "meta.json")
    meta = review.read_metadata(directory)
    if len(meta["defects"]) > 1:
        raise ValueError(f"{directory}: expected exactly one seeded defect")

    def source(path):
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"{path}: expected a regular file")
        text = path.read_text(encoding="utf-8")
        if not text.strip():
            raise ValueError(f"{path}: empty input")
        for answer in [*meta["defects"], meta["chosen_because"]]:
            if answer.strip().casefold() in text.casefold():
                raise ValueError(f"{path}: contains answer text")
        return text

    plan = source(directory / "plan.md")
    root = directory / "context"
    review.reject_symlinks(root)
    context = {}
    for path in sorted(root.iterdir()):
        if not review.NAME.fullmatch(path.name) or path.name.casefold() in ("meta.json", "plan.md"):
            raise ValueError(f"{path}: invalid context filename")
        context[path.name] = source(path)
    if not context:
        raise ValueError(f"{directory}: missing context")
    return Plan(meta["id"], meta["clean"], len(meta["defects"]), plan, context)


def prepare(fixture, directory, cache_root=None):
    worktree = directory / "worktree"
    review.git("init", "--template=", str(worktree))
    packet = directory / "packet" / "request.md"
    packet.parent.mkdir()
    # Include the source inline so a reviewer can work without shell access.
    parts = [PROMPT]
    for name, text in {"plan.md": fixture.plan, **fixture.context}.items():
        (worktree / name).write_text(text, encoding="utf-8")
        parts.append(f"## {name}\n\n{text}")
    packet.write_text("\n\n".join(parts), encoding="utf-8")
    return worktree, packet


def blind_outputs(out):
    key = {}
    failed = {}
    for directory in sorted(out.iterdir()):
        if not directory.is_dir():
            continue
        responses = []
        for path in sorted(directory.glob("*.out")):
            result = json.loads(path.with_suffix(".json").read_text())
            if result["exit"] or result["timed_out"]:
                failed.setdefault(directory.name, []).append(path.stem)
            else:
                responses.append(path)
        secrets.SystemRandom().shuffle(responses)
        for index, path in enumerate(responses, 1):
            label = f"{directory.name}/R{index}"
            destination = out / "blind" / f"{label}.out"
            destination.parent.mkdir(parents=True, exist_ok=True)
            with review.open_output(out, destination, "xb") as handle:
                handle.write(path.read_bytes())
            key[label] = path.stem
    if failed:
        key["failed"] = failed
    with review.open_output(out, out / "key.json", "x", encoding="utf-8") as handle:
        json.dump(key, handle, indent=2)


def run(args):
    out = review.run(args, section="plan_review", payload="packet", prompt=PROMPT,
                     read=read_fixture, prepare=prepare)
    if out is not None:
        blind_outputs(out)
        print(f"Results: {out}")


if __name__ == "__main__":
    review.main(run, HERE, __doc__)
