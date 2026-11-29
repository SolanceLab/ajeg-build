# build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
# solance-house — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
"""kit_settings.py - the one settings file of the build kit. Stdlib only.

The file is ~/.config/build-kit/settings.json (BUILD_KIT_SETTINGS names another path). A missing
file means every key has its default; a file that exists but cannot be read or parsed raises SettingsError. Keys:
  owner_name    the person whose yes ships a release (default "the owner")
  workspace     folder holding your records (PIPELINE.md, work-map.json ...); default none
  template_dir  the release template folder (default: the copy bundled in this skill)
  private_words / private_ids  your own private names (regex fragments) and ids release_check refuses; default none
  signer        path to a signing script (default none; ~/.claude/scripts/solance-mark.py when it exists)
  proof_scripts folder holding timestamp.py for release proofs (default none; the House folder when it exists)
  owner         the GitHub owner of your repos (default SolanceLab when house_rules is on, else none)
  house_rules   true turns on the House checks (PolyForm text, Required Notice, House copyright line, owner,
                template) and the House default signer and proof folder; default false (env SHIP_RAIL_HOUSE_RULES=1 wins)
  store_path, house_store_file, work_map_config, ships_py, root_pipeline
                paths for the store checks and the records; default none (work_map_config and
                root_pipeline default to files in the workspace when one is set)
  readme_byline one README line release_check lets through its private-name check, exactly (default none)
  handoff       {shape, template?, notes?}: the hand-off shape the user chose once; default none
Environment variables the code already honours keep precedence over the file.

CLI for shell scripts: python3 kit_settings.py get <key>  (prints the value, nothing when unset)
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SETTINGS_HINT = "~/.config/build-kit/settings.json"
BUNDLED_TEMPLATE = os.path.join(HERE, "template")
DEFAULT_OWNER_NAME = "the owner"


def home():
    return os.path.expanduser("~")


def settings_path():
    return os.environ.get("BUILD_KIT_SETTINGS") or os.path.join(home(), ".config", "build-kit", "settings.json")


class SettingsError(Exception):
    pass


def load():
    path = settings_path()
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:  # exists but unreadable or malformed: fail closed, never fall back to defaults
        raise SettingsError("cannot read settings file %s (%s)" % (path, e))
    if not isinstance(data, dict):
        raise SettingsError("settings file %s must hold a JSON object" % path)
    return data


def _str(key):
    v = load().get(key)
    return os.path.expanduser(v) if isinstance(v, str) and v.strip() else None


def owner_name():
    return _str("owner_name") or DEFAULT_OWNER_NAME


def workspace():
    return os.environ.get("SHIP_RAIL_WORKSPACE") or _str("workspace")


def template_dir():
    return os.environ.get("SHIP_RAIL_TEMPLATE") or _str("template_dir") or BUNDLED_TEMPLATE


def house_rules():
    """True when the House rules apply: SHIP_RAIL_HOUSE_RULES=1, or the house_rules setting is true."""
    if os.environ.get("SHIP_RAIL_HOUSE_RULES") == "1":
        return True
    return load().get("house_rules") is True


def template_is_set():
    """True when the settings or SHIP_RAIL_TEMPLATE name a template_dir."""
    return bool(os.environ.get("SHIP_RAIL_TEMPLATE") or _str("template_dir"))


def signer():
    """The signing script path, or None when none is set and the default does not exist."""
    v = os.environ.get("SHIP_RAIL_SOLANCE_MARK") or _str("signer")
    if v:
        return v
    if not house_rules():
        return None
    d = os.path.join(home(), ".claude", "scripts", "solance-mark.py")
    return d if os.path.isfile(d) else None


def proof_scripts():
    v = os.environ.get("SHIP_RAIL_PROOF_SCRIPTS") or _str("proof_scripts")
    if v:
        return v
    if not house_rules():
        return None
    d = os.path.join(home(), ".claude", "scripts", "solance-proof")
    return d if os.path.isdir(d) else None


def github_owner():
    return os.environ.get("SHIP_RAIL_OWNER") or _str("owner") or ("SolanceLab" if house_rules() else None)


def store_path():
    return os.environ.get("SHIP_RAIL_STORE") or _str("store_path")


def house_store_file():
    return os.environ.get("SHIP_RAIL_HOUSE_STORE") or _str("house_store_file")


def _in_workspace(key, name):
    v = _str(key)
    ws = workspace()
    return v or (os.path.join(ws, name) if ws else None)


def work_map_config():
    return _in_workspace("work_map_config", "work-map.json")


def root_pipeline():
    return os.environ.get("SIGN_GATE_ROOT_PIPELINE") or _in_workspace("root_pipeline", "PIPELINE.md")


def ships_py():
    return _str("ships_py") or "ships.py"


def handoff():
    v = load().get("handoff")
    if not isinstance(v, dict) or not isinstance(v.get("shape"), str) or not v["shape"].strip():
        return None
    out = {"shape": v["shape"].strip()}
    t = v.get("template")
    if isinstance(t, str) and t.strip():
        out["template"] = os.path.expanduser(t)
    n = v.get("notes")
    if isinstance(n, str) and n.strip():
        out["notes"] = n
    return out


def private_words():
    """The private_words setting joined with | (a lone string is one item); None when none."""
    w = load().get("private_words") or []
    w = [w] if isinstance(w, str) else w
    w = [x.strip() for x in w if isinstance(x, str) and x.strip()]
    return "|".join(w) or None


def readme_byline():
    v = load().get("readme_byline")
    return v.rstrip() if isinstance(v, str) and v.strip() else None


def no_signer_line():
    return "no signer set in " + SETTINGS_HINT


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "get":
        fn = {"signer": signer, "owner_name": owner_name, "workspace": workspace,
              "root_pipeline": root_pipeline, "readme_byline": readme_byline,
              "private_words": private_words}.get(sys.argv[2])
        try:
            v = fn() if fn else None
        except SettingsError as e:
            print(str(e), file=sys.stderr)
            sys.exit(1)
        if v:
            print(v)
        sys.exit(0)
    print(__doc__)
    sys.exit(2)
