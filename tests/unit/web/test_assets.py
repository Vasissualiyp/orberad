from __future__ import annotations

import gzip
from pathlib import Path

from agentctl_core.kernel.contrib import AssetBundle
from agentctl_core.web.assets import AssetIndex


def bundle(
    root: Path, files: dict[str, str], *, owner: str = "core", **fields: object
) -> AssetBundle:
    root.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return AssetBundle(owner, str(root), **fields)  # type: ignore[arg-type]


def test_the_build_id_is_stable_and_follows_the_content_and_names(tmp_path: Path) -> None:
    first = AssetIndex.build([bundle(tmp_path / "a", {"x.js": "1", "y.css": "2"})])
    same = AssetIndex.build([bundle(tmp_path / "b", {"y.css": "2", "x.js": "1"})])
    changed = AssetIndex.build([bundle(tmp_path / "c", {"x.js": "1!", "y.css": "2"})])
    renamed = AssetIndex.build([bundle(tmp_path / "d", {"z.js": "1", "y.css": "2"})])
    assert first.build == same.build
    assert len(first.build) == 10
    assert len({first.build, changed.build, renamed.build}) == 3


def test_static_references_in_scripts_and_styles_move_into_the_build(tmp_path: Path) -> None:
    files = {
        "a.js": 'fetch("/static/icons.svg");',
        "a.css": 'a { b: url("/static/x.png"); }',
        "a.txt": "/static/kept",
    }
    index = AssetIndex.build([bundle(tmp_path / "a", files)])
    prefix = f"/static/b/{index.build}/".encode()
    assert index.get("a.js").body == b'fetch("' + prefix + b'icons.svg");'
    assert prefix + b"x.png" in index.get("a.css").body
    assert index.get("a.txt").body == b"/static/kept"


def test_gzip_is_kept_only_when_it_saves(tmp_path: Path) -> None:
    index = AssetIndex.build([bundle(tmp_path / "a", {"big.js": "let a;\n" * 200, "tiny.js": "1"})])
    big = index.get("big.js")
    assert big.gzipped is not None
    assert gzip.decompress(big.gzipped) == big.body
    assert index.get("tiny.js").gzipped is None
    assert big.content_type.startswith("text/javascript")
    assert big.etag.startswith('"')


def test_only_the_files_of_the_bundle_exist(tmp_path: Path) -> None:
    (tmp_path / "secret.txt").write_text("secret")
    files = {"a.js": "1", ".hidden": "h", "__pycache__/c.pyc": "c"}
    made = bundle(tmp_path / "a", files)
    (tmp_path / "a" / "out.txt").symlink_to(tmp_path / "secret.txt")
    (tmp_path / "a" / "dir").symlink_to(tmp_path)
    (tmp_path / "a" / "in.js").symlink_to(tmp_path / "a" / "a.js")
    index = AssetIndex.build([made])
    assert index.get("a.js") is not None
    assert index.get("in.js") is not None
    for path in (
        "out.txt",
        "dir/secret.txt",
        "../secret.txt",
        "a/../../secret.txt",
        "/etc/passwd",
        ".hidden",
        "__pycache__/c.pyc",
        "a.js\x00",
        "a\\a.js",
        "",
    ):
        assert index.get(path) is None, path


def test_plugin_files_live_under_their_owner_and_appear_in_the_import_map(tmp_path: Path) -> None:
    core = bundle(
        tmp_path / "core",
        {
            "sdk/index.js": "export const v = 1;",
            "shell/main.js": (
                "import { v } from '../sdk/index.js';\n"
                "import {\n  w,\n} from '../kernel/w.js';\n"
                "export * from '../kernel/x.js';\n"
                "import '../kernel/side.js';\n"
                "const later = () => import('../lazy.js');\n"
                "import missing from '../none.js';\n"
            ),
            "kernel/w.js": "export const w = 1;",
            "kernel/x.js": "export const x = 1;",
            "kernel/side.js": "import '/static/kernel/y.js';",
            "kernel/y.js": "",
            "lazy.js": "",
        },
        entries=("shell/main.js",),
        css=("a.css",),
    )
    plugin = bundle(
        tmp_path / "plugin",
        {
            "page.js": "import './h.js';\nimport { api } from '@actl/sdk';",
            "h.js": "",
            "s.css": "",
        },
        owner="sample",
        entries=("page.js",),
        css=("s.css",),
    )
    index = AssetIndex.build([plugin, core])
    at = f"/static/b/{index.build}/"
    assert index.get("x/sample/page.js") is not None
    assert index.entries("app") == [f"{at}shell/main.js", f"{at}x/sample/page.js"]
    assert index.entries("app", owner="core") == [f"{at}shell/main.js"]
    assert index.plugin_entries("app") == [f"{at}x/sample/page.js"]
    assert index.css("app") == [f"{at}a.css", f"{at}x/sample/s.css"]
    assert index.import_map("app") == {
        "imports": {
            "@actl/sdk": f"{at}sdk/index.js",
            "@plugin/sample": f"{at}x/sample/page.js",
        }
    }
    loaded = {url.removeprefix(at) for url in index.preload("app")}
    assert loaded == {
        "shell/main.js",
        "sdk/index.js",
        "kernel/w.js",
        "kernel/x.js",
        "kernel/side.js",
        "kernel/y.js",
        "x/sample/page.js",
        "x/sample/h.js",
    }
    assert index.entries("login") == []
