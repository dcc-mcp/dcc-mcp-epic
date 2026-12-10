import hashlib
import json
import os
import sys
import sysconfig
from pathlib import Path

import pytest

from dcc_mcp_epic import hooks as hooks_module
from dcc_mcp_epic.hooks import invoke_hook, load_hook_manifest, probe_hook
from dcc_mcp_epic.models import CapabilityState


def _manifest(tmp_path):
    fixture = tmp_path / "hook.py"
    fixture.write_text(
        "import json,sys; print(json.dumps({'ok': True, 'operation': "
        "json.load(sys.stdin)['operation']}))",
        encoding="utf-8",
    )
    executable = sys.executable
    digest = hashlib.sha256(open(executable, "rb").read()).hexdigest()
    path = tmp_path / "hook.json"
    path.write_text(
        json.dumps(
            {
                "protocol": "epic.hook.v1",
                "name": "test-hook",
                "version": "1.0.0",
                "command": [executable, str(fixture)],
                "operations": ["fab.download.request"],
                "requires_confirmation": ["fab.download.request"],
                "sha256": digest,
            }
        ),
        encoding="utf-8",
    )
    return path


def test_hook_probe_and_confirmation_gate(tmp_path):
    spec = load_hook_manifest(_manifest(tmp_path))
    evidence = probe_hook(spec)
    assert evidence["sha256_verified"] is True
    result = invoke_hook(spec, "fab.download.request", {"asset_id": "a"})
    assert result.state is CapabilityState.HUMAN_REQUIRED


def test_hook_execute_uses_fixed_argv_and_json(tmp_path):
    spec = load_hook_manifest(_manifest(tmp_path))
    result = invoke_hook(
        spec,
        "fab.download.request",
        {
            "asset_id": "a",
            "project_path": str(tmp_path),
            "format": "fbx",
        },
        confirmed=True,
        dry_run=False,
    )
    assert result.state is CapabilityState.AVAILABLE
    assert result.details["response"]["ok"] is True


def test_read_only_hook_execution_does_not_claim_mutation(tmp_path):
    manifest = json.loads(_manifest(tmp_path).read_text(encoding="utf-8"))
    manifest["operations"] = ["fab.search.request"]
    manifest["requires_confirmation"] = []
    path = tmp_path / "read-only.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    spec = load_hook_manifest(path)
    result = invoke_hook(spec, "fab.search.request", {"query": "vfx"}, dry_run=False)
    assert result.state is CapabilityState.AVAILABLE
    assert result.details["side_effects_performed"] is False


def test_mutating_operation_must_declare_confirmation(tmp_path):
    manifest = json.loads(_manifest(tmp_path).read_text(encoding="utf-8"))
    manifest["operations"] = ["fab.download.request"]
    manifest["requires_confirmation"] = []
    path = tmp_path / "unsafe.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(ValueError, match="must require confirmation"):
        load_hook_manifest(path)


def test_hook_invoke_enforces_contract_required_fields(tmp_path):
    spec = load_hook_manifest(_manifest(tmp_path))
    result = invoke_hook(
        spec,
        "fab.download.request",
        {"asset_id": "a"},
        confirmed=True,
    )
    assert result.state is CapabilityState.UNAVAILABLE
    assert result.details["missing_fields"] == ["project_path", "format"]


def _executable_digest():
    return hashlib.sha256(Path(sys.executable).read_bytes()).hexdigest()


def _write_hook_spec(tmp_path, name, command, digest):
    spec_path = tmp_path / f"{name}.json"
    spec_path.write_text(
        json.dumps(
            {
                "protocol": "epic.hook.v1",
                "name": name,
                "version": "1.0.0",
                "command": command,
                "operations": ["fab.download.request"],
                "requires_confirmation": ["fab.download.request"],
                "sha256": digest,
            }
        ),
        encoding="utf-8",
    )
    return load_hook_manifest(spec_path)


def _invoke_hook(spec, tmp_path):
    return invoke_hook(
        spec,
        "fab.download.request",
        {"asset_id": "a", "project_path": str(tmp_path), "format": "fbx"},
        confirmed=True,
        dry_run=False,
    )


def test_source_checkout_under_interpreter_prefix_is_not_treated_as_wheel(
    tmp_path, monkeypatch
):
    """A checkout under the ``data`` path (interpreter prefix) must still get
    the PYTHONPATH bootstrap.  Only real install dirs (purelib/platlib) count;
    ``data``, ``scripts``, and ``include`` must be excluded."""
    prefix = tmp_path / "prefix"
    src_root = prefix / "src"
    pkg = src_root / "dcc_mcp_epic_probe"
    pkg.mkdir(parents=True)
    (pkg / "__main__.py").write_text(
        "import json; print(json.dumps({'imported': 'probe'}))", encoding="utf-8"
    )
    # The interpreter's sysconfig paths, with 'data' equal to the prefix that
    # contains our source checkout.  The old implementation treated every
    # value as a site path and falsely reported a wheel install.
    scheme = {
        "data": str(prefix),
        "scripts": str(prefix / "Scripts"),
        "include": str(prefix / "Include"),
        "purelib": str(prefix / "Lib" / "site-packages"),
        "platlib": str(prefix / "Lib" / "site-packages"),
        "stdlib": str(prefix / "Lib"),
    }
    monkeypatch.setattr(sysconfig, "get_paths", lambda: dict(scheme))
    monkeypatch.setattr(
        hooks_module, "__file__", str(src_root / "dcc_mcp_epic" / "hooks.py")
    )
    # An inherited entry that cannot satisfy the import; bootstrap must add src.
    monkeypatch.setenv("PYTHONPATH", str(tmp_path / "unrelated"))

    spec = _write_hook_spec(
        tmp_path,
        "prefix-checkout-hook",
        [sys.executable, "-S", "-m", "dcc_mcp_epic_probe"],
        _executable_digest(),
    )
    result = _invoke_hook(spec, tmp_path)

    assert result.state is CapabilityState.AVAILABLE
    assert result.details["response"]["imported"] == "probe"


def test_runs_from_site_packages_ignores_non_import_scheme_paths(tmp_path, monkeypatch):
    """Direct contract: a root under data/scripts/include is a source checkout;
    a root under purelib/platlib is an install.  ``data`` may equal the prefix."""
    prefix = tmp_path / "prefix"
    scheme = {
        "data": str(prefix),
        "scripts": str(prefix / "Scripts"),
        "include": str(prefix / "Include"),
        "platinclude": str(prefix / "Include"),
        "purelib": str(prefix / "Lib" / "site-packages"),
        "platlib": str(prefix / "Lib" / "site-packages"),
        "stdlib": str(prefix / "Lib"),
        "platstdlib": str(prefix / "Lib"),
    }
    monkeypatch.setattr(sysconfig, "get_paths", lambda: dict(scheme))

    # Source checkout just below the prefix (not in any import directory).
    checkout = prefix / "src" / "dcc_mcp_epic"
    assert hooks_module._runs_from_site_packages(str(checkout)) is False
    # The prefix itself is the data path - still not an install location.
    assert hooks_module._runs_from_site_packages(str(prefix)) is False

    # An actual installed package under purelib/platlib is a wheel install.
    installed = prefix / "Lib" / "site-packages" / "dcc_mcp_epic"
    assert hooks_module._runs_from_site_packages(str(installed)) is True


def test_python_module_hook_imports_package_from_source_checkout(
    tmp_path, monkeypatch
):
    """A ``python -m`` hook must import the package from the source checkout
    even when only the parent process has it on its import path.  -S excludes
    site-packages so a wheel install cannot mask a missing bootstrap."""
    # Controlled source root: hooks.__file__ -> <root>/dcc_mcp_epic/hooks.py,
    # so package_root is <root>.  The probe package lives only there.
    src_root = tmp_path / "src"
    pkg = src_root / "dcc_mcp_epic_probe"
    pkg.mkdir(parents=True)
    (pkg / "__main__.py").write_text(
        "import json; print(json.dumps({'imported': 'probe'}))", encoding="utf-8"
    )
    monkeypatch.setattr(
        hooks_module, "__file__", str(src_root / "dcc_mcp_epic" / "hooks.py")
    )
    monkeypatch.setattr(hooks_module, "_runs_from_site_packages", lambda root: False)
    # Inherited entry that cannot satisfy the import; bootstrap must add src.
    monkeypatch.setenv("PYTHONPATH", str(tmp_path / "unrelated"))

    spec = _write_hook_spec(
        tmp_path,
        "module-hook",
        [sys.executable, "-S", "-m", "dcc_mcp_epic_probe"],
        _executable_digest(),
    )
    result = _invoke_hook(spec, tmp_path)

    assert result.state is CapabilityState.AVAILABLE
    assert result.details["response"]["imported"] == "probe"


def test_inherited_pythonpath_keeps_empty_segments(tmp_path, monkeypatch):
    """An empty PYTHONPATH entry means the working directory for the hook
    child.  A script hook outside that directory imports its dependencies
    from cwd; the bootstrap must not discard the empty entry."""
    monkeypatch.setattr(
        hooks_module, "__file__", str(tmp_path / "src" / "dcc_mcp_epic" / "hooks.py")
    )
    monkeypatch.setattr(hooks_module, "_runs_from_site_packages", lambda root: False)

    # The dependency lives in cwd, while the hook script lives elsewhere, so
    # sys.path[0] (the script directory) cannot satisfy the import.
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    sentinel = "hook_pythonpath_helper"
    (tmp_path / f"{sentinel}.py").write_text("VALUE = 42\n", encoding="utf-8")
    hook = scripts / "read_helper.py"
    hook.write_text(
        f"import json, {sentinel}\n"
        f"print(json.dumps({{'value': {sentinel}.VALUE}}))\n",
        encoding="utf-8",
    )
    spec = _write_hook_spec(
        tmp_path, "script-hook", [sys.executable, str(hook)], _executable_digest()
    )
    # A bare separator is an explicitly set PYTHONPATH with one empty entry
    # (the working directory).  The old filter turned it into an empty value
    # and the child could no longer import the helper.
    monkeypatch.setenv("PYTHONPATH", os.pathsep)
    monkeypatch.chdir(tmp_path)

    result = _invoke_hook(spec, tmp_path)

    # Import succeeds only while the empty PYTHONPATH entry survives into the
    # child; filtering it out made this return capability_unavailable.
    assert result.state is CapabilityState.AVAILABLE
    assert result.details["response"]["value"] == 42


def test_installed_wheel_does_not_export_site_packages_to_hook(tmp_path, monkeypatch):
    """For an installed wheel the child keeps its own dependency environment:
    this interpreter's site-packages is never added to the hook's PYTHONPATH."""
    original = "original_hook_path"
    monkeypatch.setenv("PYTHONPATH", original)
    monkeypatch.setattr(hooks_module, "_runs_from_site_packages", lambda root: True)

    hook = tmp_path / "echo_pythonpath.py"
    hook.write_text(
        "import json,os; print(json.dumps({'pythonpath': os.environ.get('PYTHONPATH','')}))",
        encoding="utf-8",
    )
    spec = _write_hook_spec(
        tmp_path,
        "installed-hook",
        [sys.executable, str(hook)],
        _executable_digest(),
    )

    result = _invoke_hook(spec, tmp_path)

    assert result.state is CapabilityState.AVAILABLE
    assert result.details["response"]["pythonpath"] == original
