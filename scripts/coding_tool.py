"""The file half of `./oaf coding-tool`: reads and writes `coding-tools.json`, nothing else.

`./oaf` runs this in a throwaway container from the release's engine-a image (the host needs only
git, curl and Docker), with the install folder mounted read-only: it prints the new file and
`./oaf` writes it. Standard library only.

    coding_tool.py engine-a RELEASE                  the engine-a image the release pins
    coding_tool.py has FILE NAME VERSION             exit 0 when NAME VERSION is listed, else 1
    coding_tool.py add FILE NAME IMAGE BUILT_ON DESCRIPTOR_JSON   print FILE with the tool added
    coding_tool.py remove FILE NAME [VERSION]        print FILE without it; exit 4 if not listed
    coding_tool.py list FILE                         one line per tool: name version engine image
    coding_tool.py count FILE                        how many tools FILE lists

A FILE that does not exist is an empty list.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gen_compose  # noqa: E402

NOT_LISTED = 4


def _tools(path: str) -> list[dict]:
    file = Path(path)
    if not file.exists():
        return []
    data = json.loads(file.read_text())
    tools = data.get("tools") if isinstance(data, dict) else None
    if not isinstance(tools, list):
        raise SystemExit(f"{path}: expected {{\"tools\": [...]}}")
    return tools


def _dump(tools: list[dict]) -> str:
    return json.dumps({"tools": tools}, indent=2, sort_keys=True) + "\n"


def _version(tool: dict) -> str:
    return str((tool.get("descriptor") or {}).get("version"))


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__, file=sys.stderr)
        return 2
    command, args = argv[0], argv[1:]
    if command == "engine-a" and len(args) == 1:
        manifest = gen_compose.parse_manifest(Path(args[0]).read_text())
        piece = manifest["pieces"].get(gen_compose.ENGINE_A_PIECE)
        if not piece:
            print(f"{args[0]} pins no {gen_compose.ENGINE_A_PIECE}", file=sys.stderr)
            return 1
        print(piece["image"])
        return 0
    if command == "has" and len(args) == 3:
        path, name, version = args
        return 0 if any(t.get("name") == name and _version(t) == version
                        for t in _tools(path)) else 1
    if command == "add" and len(args) == 5:
        path, name, image, built_on, descriptor_file = args
        entry = json.loads(Path(descriptor_file).read_text())
        entry["image_digest"] = image.rsplit("@", 1)[1]
        version = str(entry.get("version"))
        tools = [t for t in _tools(path) if not (t.get("name") == name and _version(t) == version)]
        tools.append({
            "name": name,
            "piece": gen_compose._coding_tool_piece(name, version),
            "image": image,
            "built_on": built_on,
            "descriptor": entry,
        })
        sys.stdout.write(_dump(tools))
        return 0
    if command == "remove" and len(args) in (2, 3):
        path, name = args[0], args[1]
        version = args[2] if len(args) == 3 else None
        tools = _tools(path)
        kept = [t for t in tools
                if not (t.get("name") == name and version in (None, _version(t)))]
        if len(kept) == len(tools):
            print(f"{name}{'@' + version if version else ''} is not added", file=sys.stderr)
            return NOT_LISTED
        sys.stdout.write(_dump(kept))
        return 0
    if command == "list" and len(args) == 1:
        for tool in _tools(args[0]):
            descriptor = tool.get("descriptor") or {}
            print(f"{tool.get('name')} {_version(tool)} {descriptor.get('engine_id')} "
                  f"{tool.get('image')}")
        return 0
    if command == "count" and len(args) == 1:
        print(len(_tools(args[0])))
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
