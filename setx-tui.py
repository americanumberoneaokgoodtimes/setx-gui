#!/usr/bin/env python3
"""
setx-tui -- A colorful, informational front-end for the Windows `setx` command.

Browse, edit, and delete user and system environment variables from a single
full-screen interface. Every write is performed with `setx` and then verified by
reading the value back.

Controls
--------
    UP / DOWN      Move the highlight
    A              Add a new variable
    ENTER          Edit the selected variable (label + value)
    D              Delete the selected variable (with confirmation)
    S              Toggle User <-> System variables (system may need admin)
    R              Refresh the current list
    Q / ESC        Quit

CLI flags
---------
    --system       Start in System scope (requires admin; triggers UAC if needed)

Requires: Python 3.8+, `rich` (on Windows, `keyboard` is not needed).
Missing dependencies are detected and installed automatically on startup.
"""

import ctypes
import importlib
import os
import signal
import subprocess
import sys
import winreg
from dataclasses import dataclass

# msvcrt is stdlib on Windows; import once at module level.
try:
    import msvcrt
except ImportError:
    msvcrt = None


# --------------------------------------------------------------------------- #
# Terminal cleanup on abrupt exit (Ctrl+C, crash) so alternate buffer is restored.
# --------------------------------------------------------------------------- #

_original_console_modes = {}  # handle -> mode

def _save_console_mode():
    """Save the current console modes so we can restore them on exit."""
    global _original_console_modes
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        # Save both input and output handles
        for handle_id, handle_name in [(-10, "STD_INPUT_HANDLE"), (-11, "STD_OUTPUT_HANDLE")]:
            handle = kernel32.GetStdHandle(handle_id)
            mode = ctypes.wintypes.DWORD()
            if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                _original_console_modes[handle] = mode.value
    except Exception:  # noqa: BLE001
        pass


def _restore_console_mode():
    """Restore the saved console modes."""
    global _original_console_modes
    if _original_console_modes:
        try:
            import ctypes
            kernel32 = ctypes.windll.kernel32
            for handle, mode in _original_console_modes.items():
                kernel32.SetConsoleMode(handle, mode)
        except Exception:  # noqa: BLE001
            pass
        _original_console_modes.clear()


def _handle_sigint(signum, frame):
    """Signal handler for Ctrl+C: restore terminal and exit cleanly."""
    _restore_console_mode()
    sys.exit(130)


signal.signal(signal.SIGINT, _handle_sigint)
signal.signal(signal.SIGTERM, _handle_sigint)


# --------------------------------------------------------------------------- #
# Dependency bootstrap -- runs before third-party imports below.
# Checks for required packages and pip-installs any that are missing.
# Uses only the standard library so it works on a bare Python install.
# --------------------------------------------------------------------------- #

# On Windows we use msvcrt for input (no external deps needed for that).
# keyboard is only needed on non-Windows platforms.
REQUIRED_PACKAGES = {
    "rich": "rich",
}
if sys.platform != "win32":
    REQUIRED_PACKAGES["keyboard"] = "keyboard"


def _pip_install(package: str) -> bool:
    """Install a package with pip. Returns True on success."""
    # Skip --user when in a virtualenv so packages go into the venv.
    in_venv = hasattr(sys, "real_prefix") or (
        hasattr(sys, "base_prefix") and sys.base_prefix != sys.prefix)
    user_flag = [] if in_venv else ["--user"]
    print(f"   Installing {package} ...", end="", flush=True)
    extra = {"creationflags": 0x08000000} if sys.platform == "win32" else {}
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "pip", "install", *user_flag, package],
            capture_output=True, text=True, timeout=300,
            **extra,
        )
    except subprocess.TimeoutExpired:
        print(" timed out")
        return False
    except Exception as exc:  # noqa: BLE001
        print(f" failed ({exc})")
        return False
    if proc.returncode == 0:
        print(" done")
        return True
    print(" failed")
    msg = (proc.stderr or proc.stdout or "").strip().splitlines()
    if msg:
        print(f"   pip: {msg[-1]}")
    return False


def ensure_dependencies() -> bool:
    """
    Ensure all REQUIRED_PACKAGES are importable, installing missing ones.
    Returns True if everything is available afterwards.
    """
    missing = []
    for module, package in REQUIRED_PACKAGES.items():
        try:
            importlib.import_module(module)
        except ImportError:
            missing.append((module, package))

    if not missing:
        return True

    print("setx-tui: missing dependencies detected:")
    for module, package in missing:
        print(f"   - {package}")
    print("Attempting automatic installation (via pip) ...")

    failed = []
    for module, package in missing:
        if not _pip_install(package):
            failed.append(package)

    # Re-check after installs.
    still_missing = []
    for module, package in REQUIRED_PACKAGES.items():
        try:
            importlib.import_module(module)
        except ImportError:
            still_missing.append(package)

    if still_missing:
        print()
        print("ERROR: could not install: " + ", ".join(still_missing))
        print("Install them manually, then re-run:")
        print(f"   {sys.executable} -m pip install " + " ".join(still_missing))
        return False

    print("All dependencies are ready.")
    return True


if not ensure_dependencies():
    sys.exit(1)


try:
    from rich.align import Align
    from rich.live import Live
    from rich.panel import Panel
    from rich.table import Table
    from rich.text import Text
except ImportError:  # pragma: no cover
    sys.exit("The 'rich' library is required. Install it with:  pip install rich")

try:
    import keyboard
except ImportError:  # pragma: no cover
    keyboard = None


# --------------------------------------------------------------------------- #
# Windows API helpers (reads only -- writes always go through setx)
# --------------------------------------------------------------------------- #

def _win_is_admin() -> bool:
    """Return True if the current process has administrator rights."""
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _win_read_scope(scope: str) -> dict:
    """
    Read environment variables for a scope ('user' or 'system').

    These are read-only lookups; setx cannot read values, so this does not
    violate the 'all writes go through setx' rule. Both scopes are read from the
    registry, which is exactly where setx stores them:
        user   -> HKCU\\Environment
        system -> HKLM\\...\\Session Manager\\Environment
    """
    if scope == "user":
        hive, sub = winreg.HKEY_CURRENT_USER, r"Environment"
    else:
        hive = winreg.HKEY_LOCAL_MACHINE
        sub = r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"

    result: dict = {}
    key = winreg.OpenKey(hive, sub)
    try:
        i = 0
        while True:
            try:
                name, value, _ = winreg.EnumValue(key, i)
            except OSError:
                break
            result[name] = value
            i += 1
    finally:
        winreg.CloseKey(key)
    return result


# --------------------------------------------------------------------------- #
# Validation helpers
# --------------------------------------------------------------------------- #

# Windows env var name rules: cannot be empty, cannot contain '=',
# and for compatibility should avoid characters that cause issues in
# batch files / command prompts: % ! ^ & | < > ( ) [ ] { } ; , ' " * ? : / \ # `
# We'll reject the most problematic ones.
_INVALID_NAME_CHARS = set("=!%^&|<>[]{};,'\"*`?:/\\#")


def _validate_var_name(name: str) -> tuple[bool, str]:
    """Validate a variable name. Returns (ok, error_message)."""
    if not name:
        return False, "Variable name cannot be empty."
    if len(name) > 255:
        return False, "Variable name exceeds 255-character limit."
    if name[0].isdigit():
        return False, "Variable name should not start with a digit (batch file compatibility)."
    bad = [c for c in name if c in _INVALID_NAME_CHARS]
    if bad:
        return False, f"Variable name contains invalid characters: {' '.join(sorted(set(bad)))}"
    return True, ""


def _validate_var_value(value: str) -> tuple[bool, str]:
    """Validate a variable value. Returns (ok, error_message)."""
    if len(value) > 1024:
        return False, "Value exceeds setx 1024-character limit."
    if "\n" in value or "\r" in value:
        return False, "Value cannot contain newlines."
    return True, ""


# --------------------------------------------------------------------------- #
# Data model
# --------------------------------------------------------------------------- #

@dataclass
class Var:
    name: str
    value: str


# --------------------------------------------------------------------------- #
# setx operations (every mutation funnels through here)
# --------------------------------------------------------------------------- #

def setx_write(scope: str, name: str, value: str) -> tuple[bool, str]:
    """Write a variable using setx. Returns (ok, message)."""
    cmd = ["setx", name, value]
    if scope == "system":
        cmd.insert(1, "/M")
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=10,
            creationflags=0x08000000,  # CREATE_NO_WINDOW
        )
    except subprocess.TimeoutExpired:
        return False, "setx timed out after 10 seconds."
    except Exception as exc:  # noqa: BLE001
        return False, f"Failed to launch setx: {exc}"

    out = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    if proc.returncode == 0:
        return True, out or "setx reported success."
    return False, err or out or f"setx exited with code {proc.returncode}."


def setx_delete(scope: str, name: str) -> tuple[bool, str]:
    """
    Delete a variable.

    Note: setx has no delete verb -- `setx NAME ""` leaves an *empty* variable
    behind rather than removing it. True deletion therefore uses `reg delete`
    against the same registry location setx writes to. This is the only reliable
    way to remove a variable.
    """
    if scope == "system":
        hive = r"HKLM\SYSTEM\CurrentControlSet\Control\Session Manager\Environment"
    else:
        hive = r"HKCU\Environment"
    cmd = ["reg", "delete", hive, "/v", name, "/f"]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=10,
            creationflags=0x08000000,  # CREATE_NO_WINDOW
        )
    except subprocess.TimeoutExpired:
        return False, "reg delete timed out after 10 seconds."
    except Exception as exc:  # noqa: BLE001
        return False, f"Failed to launch reg: {exc}"

    out = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    if proc.returncode == 0:
        return True, out or "Variable deleted."
    return False, err or out or f"reg exited with code {proc.returncode}."


# --------------------------------------------------------------------------- #
# Application
# --------------------------------------------------------------------------- #

class SetxTui:
    SCOPES = ("user", "system")

    def __init__(self):
        self.scope = "system" if "--system" in sys.argv else "user"
        self.vars: list[Var] = []
        self.sel = 0
        self.scroll_top = 0         # index of first visible row in _table()
        self.mode = "list"          # list | edit | confirm_delete
        self.status = "Ready."
        self.status_kind = "info"   # info | ok | warn | error
        self.edit_name = ""
        self.edit_value = ""
        self.edit_field = "name"    # name | value
        self.edit_is_new = False    # True when adding a brand-new variable
        self.pending_delete: Var | None = None
        self.is_admin = _win_is_admin()
        self._live = None           # set by run() so mutations can trigger a mid-op refresh
        self.refresh()

    # -- data ------------------------------------------------------------- #

    def refresh(self, announce: bool = True):
        try:
            data = _win_read_scope(self.scope)
            self.vars = sorted(
                (Var(k, v) for k, v in data.items()),
                key=lambda x: x.name.upper(),
            )
            if self.sel >= len(self.vars):
                self.sel = max(0, len(self.vars) - 1)
            if announce:
                self.report(
                    f"Loaded {len(self.vars)} {self.scope} variable(s).",
                    "ok",
                )
        except Exception as exc:  # noqa: BLE001
            self.vars = []
            self.report(f"Could not read {self.scope} variables: {exc}", "error")
        self._ensure_sel_visible()

    def _visible_rows(self) -> int:
        """How many variable rows fit inside the table panel given the current terminal height."""
        try:
            lines = os.get_terminal_size().lines
        except OSError:
            lines = 24
        # Fixed chrome: header (~4) + help (~7) + footer (~3) + table borders+title (~4)
        return max(3, lines - 18)

    def _ensure_sel_visible(self):
        """Adjust scroll_top so self.sel is always inside the visible window."""
        visible = self._visible_rows()
        if self.sel < self.scroll_top:
            self.scroll_top = self.sel
        elif self.sel >= self.scroll_top + visible:
            self.scroll_top = self.sel - visible + 1
        max_top = max(0, len(self.vars) - visible)
        self.scroll_top = max(0, min(self.scroll_top, max_top))

    def report(self, msg: str, kind: str = "info"):
        self.status = msg
        self.status_kind = kind

    # -- rendering -------------------------------------------------------- #

    def _header(self) -> Panel:
        scope_color = "cyan" if self.scope == "user" else "magenta"
        admin = "ELEVATED (admin)" if self.is_admin else "standard user"
        text = Text.assemble(
            ("setx", "bold bright_white"),
            ("  -  Environment Variable Manager\n", "dim"),
            ("Scope: ", "dim"),
            (self.scope.upper(), f"bold {scope_color}"),
            ("    Privilege: ", "dim"),
            (admin, "yellow" if self.is_admin else "dim"),
        )
        return Panel(
            Align.center(text),
            border_style=scope_color,
            padding=(0, 1),
        )

    def _table(self) -> Panel:
        table = Table.grid(expand=True)
        table.add_column(ratio=2, no_wrap=True)
        table.add_column(ratio=3, no_wrap=True, overflow="ellipsis")
        color = "cyan" if self.scope == "user" else "magenta"

        if not self.vars:
            table.add_row(Text("  (no variables in this scope — press A to add)", "dim"))
        else:
            visible = self._visible_rows()
            top = self.scroll_top
            shown = self.vars[top:top + visible]

            if top > 0:
                table.add_row(
                    Text(f"  ↑ {top} more above", "dim"),
                    Text("", ""),
                )
            for i, var in enumerate(shown):
                abs_i = top + i
                marker = "▶" if abs_i == self.sel else " "
                style = f"bold black on {color}" if abs_i == self.sel else ""
                name_txt = Text(f"{marker} {var.name}", style=style or "bright_white")
                val = var.value.replace("\n", " ")
                val_txt = Text(val, style=style or "dim")
                table.add_row(name_txt, val_txt)
            remaining = len(self.vars) - top - len(shown)
            if remaining > 0:
                table.add_row(
                    Text(f"  ↓ {remaining} more below", "dim"),
                    Text("", ""),
                )

        return Panel(
            table,
            title=f" {self.scope.upper()} VARIABLES "
                  f"({len(self.vars)}) ",
            title_align="left",
            border_style=color,
        )

    def _footer(self) -> Panel:
        k = self.status_kind
        color = {"info": "dim", "ok": "green",
                 "warn": "yellow", "error": "bright_red"}[k]
        return Panel(
            Text(self.status, style=color),
            title=" STATUS ",
            title_align="left",
            border_style=color,
        )

    def _help_panel(self) -> Panel:
        keys = Table.grid(padding=(0, 2))
        keys.add_column()
        keys.add_column()
        keys.add_column()
        keys.add_column()
        keys.add_column()
        keys.add_column()
        keys.add_row(
            Text("↑/↓", "bright_cyan"), Text("navigate", "dim"),
            Text("A", "bright_blue"), Text("add new", "dim"),
            Text("ENTER", "bright_green"), Text("edit", "dim"),
        )
        keys.add_row(
            Text("D", "bright_red"), Text("delete", "dim"),
            Text("S", "bright_magenta"), Text("switch scope", "dim"),
            Text("R", "bright_yellow"), Text("refresh", "dim"),
        )
        keys.add_row(
            Text("Q / ESC", "bright_white"), Text("quit / cancel", "dim"),
            Text("", ""), Text("", ""),
            Text("", ""), Text("", ""),
        )
        notes = Text.assemble(
            ("Notes: ", "bold dim"),
            ("writes use setx + read-back verify · values capped at 1024 chars · "
             "changes apply to new processes only · system scope may need admin (UAC) · "
             "pass --system to start in system scope",
             "dim"),
        )
        inner = Table.grid(padding=(0, 1))
        inner.add_column()
        inner.add_row(keys)
        inner.add_row(notes)
        return Panel(inner, title=" HELP ", title_align="left",
                     border_style="blue", padding=(0, 1))

    def render(self):
        if self.mode == "edit":
            body = self._edit_panel()
        elif self.mode == "confirm_delete":
            body = self._confirm_panel()
        else:
            body = self._table()

        root = Table.grid(expand=True)
        root.add_column(ratio=1)
        root.add_row(self._header())
        root.add_row(self._help_panel())
        root.add_row(body)
        root.add_row(self._footer())
        return root

    def _edit_panel(self) -> Panel:
        is_name = self.edit_field == "name"
        CURSOR = "█"

        if is_name:
            name_lbl = Text("NAME  ▶ ", "bold bright_green")
            name_txt = Text((self.edit_name or "") + CURSOR, "bold black on green")
            val_lbl  = Text("VALUE   ", "dim")
            val_txt  = Text(self.edit_value or "(empty)", "dim yellow")
        else:
            name_lbl = Text("NAME    ", "dim")
            name_txt = Text(self.edit_name or "(empty)", "dim green")
            val_lbl  = Text("VALUE ▶ ", "bold bright_yellow")
            val_txt  = Text((self.edit_value or "") + CURSOR, "bold black on yellow")

        form = Table.grid(padding=(0, 2))
        form.add_column(justify="right")
        form.add_column()
        form.add_row(name_lbl, name_txt)
        form.add_row(val_lbl, val_txt)
        form.add_row(Text("", ""),
                     Text("TAB / ↑↓ switch field · ENTER save · ESC cancel", "dim"))
        title = " NEW VARIABLE " if self.edit_is_new else " EDIT VARIABLE "
        color = "blue" if self.edit_is_new else "green"
        return Panel(form, title=title, title_align="left", border_style=color)

    def _confirm_panel(self) -> Panel:
        v = self.pending_delete
        text = Text.assemble(
            ("Delete variable?\n\n", "bold bright_red"),
            (v.name if v else "", "bold bright_white"),
            ("\n\n", ""),
            ("Y", "green"), (" = delete    ", "dim"),
            ("N / ESC", "red"), (" = cancel", "dim"),
        )
        return Panel(Align.center(text), title=" CONFIRM DELETE ",
                     title_align="left", border_style="red")

    # -- input handling --------------------------------------------------- #

    def handle(self, key: str):
        if self.mode == "edit":
            return self._handle_edit(key)
        if self.mode == "confirm_delete":
            return self._handle_confirm(key)
        return self._handle_list(key)

    def _handle_list(self, key: str):
        if key == "up":
            if self.vars:
                self.sel = max(0, self.sel - 1)
                self._ensure_sel_visible()
        elif key == "down":
            if self.vars:
                self.sel = min(len(self.vars) - 1, self.sel + 1)
                self._ensure_sel_visible()
        elif key == "enter":
            if self.vars:
                v = self.vars[self.sel]
                self.edit_name, self.edit_value = v.name, v.value
                self.edit_field = "name"
                self.edit_is_new = False
                self.mode = "edit"
                self.report(f"Editing '{v.name}'.", "info")
            else:
                self.report("No variable to edit.", "warn")
        elif key == "a":
            self.edit_name, self.edit_value = "", ""
            self.edit_field = "name"
            self.edit_is_new = True
            self.mode = "edit"
            self.report("New variable: enter a name and value.", "info")
        elif key == "d":
            if self.vars:
                self.pending_delete = self.vars[self.sel]
                self.mode = "confirm_delete"
                self.report("Confirm deletion (Y/N).", "warn")
            else:
                self.report("No variable to delete.", "warn")
        elif key == "s":
            self.toggle_scope()
        elif key == "r":
            self.refresh()
        elif key in ("q", "esc"):
            raise SystemExit(0)

    def _handle_edit(self, key: str):
        if key == "esc":
            self.mode = "list"
            self.report("Edit cancelled.", "info")
        elif key in ("tab", "up", "down"):
            self.edit_field = "value" if self.edit_field == "name" else "name"
        elif key == "enter":
            self._commit_edit()
        elif key == "backspace":
            if self.edit_field == "name":
                self.edit_name = self.edit_name[:-1]
            else:
                self.edit_value = self.edit_value[:-1]
        elif key == "space":
            if self.edit_field == "name":
                self.edit_name += " "
            else:
                self.edit_value += " "
        elif len(key) == 1 and key.isprintable():
            # Only allow printable, non-control characters (space and above, not DEL)
            if self.edit_field == "name":
                self.edit_name += key
            else:
                self.edit_value += key

    def _handle_confirm(self, key: str):
        if key == "y":
            self._commit_delete()
        else:  # n, esc, anything else cancels
            self.mode = "list"
            self.pending_delete = None
            self.report("Deletion cancelled.", "info")

    # -- mutations -------------------------------------------------------- #

    def _commit_edit(self):
        name = self.edit_name.strip()
        value = self.edit_value

        ok, msg = _validate_var_name(name)
        if not ok:
            self.report(msg, "error")
            return
        ok, msg = _validate_var_value(value)
        if not ok:
            self.report(msg, "error")
            return

        # Check command-line length limit (Windows max is ~8191 chars for cmd.exe).
        # setx NAME VALUE + overhead. Rough estimate: len(name) + len(value) + 20.
        if len(name) + len(value) > 8000:
            self.report(
                f"Combined name+value length ({len(name) + len(value)}) exceeds "
                "Windows command-line limit (~8191 chars).", "error")
            return

        try:
            existed = name in _win_read_scope(self.scope)
        except OSError as exc:
            self.report(f"Could not read registry before write: {exc}", "error")
            return
        if self.edit_is_new and existed:
            self.report(
                f"'{name}' already exists -- overwriting with the new value.",
                "warn")
        elif not self.edit_is_new and not existed:
            self.report(
                f"'{name}' no longer exists -- it will be created.", "warn")

        # Show "Writing..." before the blocking setx call.
        self.report(f"Writing '{name}' via setx ...", "info")
        if self._live is not None:
            self._live.update(self.render())
            self._live.refresh()

        ok, msg = setx_write(self.scope, name, value)
        if not ok:
            self.report(f"setx failed: {msg}", "error")
            self.mode = "list"
            self.edit_is_new = False
            return

        # verify by read-back
        try:
            current = _win_read_scope(self.scope)
        except OSError as exc:
            self.report(
                f"setx said OK but could not verify (registry read failed: {exc}).",
                "warn")
            self.mode = "list"
            self.edit_is_new = False
            self.refresh(announce=False)
            return
        actual = current.get(name)
        if actual is None:
            self.report(
                f"setx said OK but '{name}' is not present after write. "
                f"({msg})", "warn")
        elif actual != value:
            self.report(
                f"setx wrote '{name}' but read-back differs "
                f"(got {len(actual)} chars, expected {len(value)}).", "warn")
        else:
            self.report(
                f"Success: '{name}' saved ({len(value)} chars). "
                f"New processes will see it.", "ok")

        self.mode = "list"
        self.edit_is_new = False
        self.refresh(announce=False)
        # keep selection on the edited variable
        for i, v in enumerate(self.vars):
            if v.name == name:
                self.sel = i
                break
        self._ensure_sel_visible()

    def _commit_delete(self):
        v = self.pending_delete
        self.mode = "list"
        self.pending_delete = None
        if not v:
            return
        self.report(f"Deleting '{v.name}' via reg ...", "info")
        ok, msg = setx_delete(self.scope, v.name)
        if not ok:
            self.report(f"Delete failed: {msg}", "error")
            self.refresh(announce=False)
            return
        current = _win_read_scope(self.scope)
        if v.name in current:
            self.report(
                f"Delete reported OK but '{v.name}' still exists.",
                "warn")
        else:
            self.report(f"Success: '{v.name}' deleted.", "ok")
        self.refresh(announce=False)

    # -- scope ------------------------------------------------------------ #

    def toggle_scope(self):
        if self.scope == "user":
            if not self.is_admin:
                self.report(
                    "System variables need administrator rights. "
                    "Relaunching elevated (approve the UAC prompt) ...",
                    "warn")
                elevated = self._relaunch_elevated()
                if not elevated:
                    # Elevation failed or was cancelled; stay in user scope.
                    return
            self.scope = "system"
            self.is_admin = _win_is_admin()
            self.report("Switched to SYSTEM variables.", "ok")
        else:
            self.scope = "user"
            self.report("Switched to USER variables.", "ok")
        self.sel = 0
        self.scroll_top = 0
        self.refresh(announce=False)

    def _relaunch_elevated(self):
        """Relaunch this script elevated via ShellExecuteW runas.
        Returns True if elevation was launched (original process should exit),
        False if elevation failed/was cancelled (original process continues)."""
        if _win_is_admin():
            return True
        try:
            script = os.path.abspath(__file__)
            # Preserve all original command-line arguments
            params = " ".join(f'"{arg}"' if " " in arg else arg
                              for arg in [script] + sys.argv[1:])
            rc = ctypes.windll.shell32.ShellExecuteW(
                None, "runas", sys.executable, params, None, 1)
            if rc <= 32:
                self.report(
                    "Elevation was cancelled or failed. Staying in USER scope.",
                    "error")
                return False
            # elevated instance is starting; exit this one
            sys.exit(0)
        except Exception as exc:  # noqa: BLE001
            self.report(f"Could not elevate: {exc}", "error")
            return False

    # -- main loop -------------------------------------------------------- #

    def run(self):
        if keyboard is None and sys.platform != "win32":
            # On non-Windows, keyboard is the only option if msvcrt isn't available.
            self.report(
                "The 'keyboard' library is not installed; "
                "arrow-key navigation may be unavailable.", "warn")

        # Save console mode so we can restore it if killed (Ctrl+C, crash).
        _save_console_mode()

        # Event-driven redraw: only repaint when a key actually changes state,
        # which eliminates the flicker of a fixed-rate refresh loop.
        with Live(self.render(), refresh_per_second=30,
                  screen=True, transient=False, auto_refresh=False) as live:
            self._live = live
            live.refresh()
            try:
                while True:
                    key = self._read_key()
                    if key is None:
                        continue
                    try:
                        self.handle(key)
                    except SystemExit:
                        raise
                    except Exception as exc:  # noqa: BLE001
                        self.report(f"Internal error: {exc}", "error")
                    live.update(self.render())
                    live.refresh()
            finally:
                self._live = None
                _restore_console_mode()

    def _read_key(self):
        """
        Block until a relevant key is pressed; return a normalized name.

        Uses msvcrt (stdlib) on Windows, which reads directly from the console.
        This is reliable and needs no admin rights, unlike the 'keyboard'
        global-hook library which can conflict with the alternate screen buffer.
        """
        if msvcrt is not None:
            ch = msvcrt.getwch()
            # Ctrl+C (0x03) - raise KeyboardInterrupt for clean exit
            if ch == "\x03":
                raise KeyboardInterrupt
            # Arrow keys / extended keys arrive as a 0x00 or 0xe0 prefix
            # followed by a scan code.
            if ch in ("\x00", "\xe0"):
                code = msvcrt.getwch()
                # Map scan codes (both as chars and their ordinal values)
                scan_map = {
                    # Standard arrow keys and navigation
                    # Scan codes match their ASCII values: H=72 Up, P=80 Down,
                    # K=75 Left, M=77 Right, G=71 Home, O=79 End,
                    # I=73 PageUp, Q=81 PageDown, R=82 Insert, S=83 Delete
                    "H": "up", "P": "down", "K": "left", "M": "right",
                    "G": "home", "O": "end", "I": "pageup", "Q": "pagedown",
                    "R": "insert", "S": "delete",
                    # Function keys F1-F10 (scan codes 59-68 = ';' through 'D')
                    ";": "f1", "<": "f2", "=": "f3", ">": "f4",
                    "?": "f5", "@": "f6", "A": "f7", "B": "f8",
                    "C": "f9", "D": "f10",
                    # F11=133, F12=134 (> 127, not in this char map; handled by ord_map)
                }
                # Also try ordinal lookup
                result = scan_map.get(code)
                if result is None:
                    # Try by ordinal value
                    ord_map = {
                        72: "up", 80: "down", 75: "left", 77: "right",
                        71: "home", 79: "end", 73: "pageup", 81: "pagedown",
                        82: "insert", 83: "delete",
                        59: "f1", 60: "f2", 61: "f3", 62: "f4",
                        63: "f5", 64: "f6", 65: "f7", 66: "f8",
                        67: "f9", 68: "f10", 133: "f11", 134: "f12",
                    }
                    result = ord_map.get(ord(code), f"ext:{code}")
                return result
            return self._norm(ch)

        # Fallback to the 'keyboard' library if msvcrt is unavailable (non-Windows).
        if keyboard is not None:
            try:
                event = keyboard.read_event(suppress=False)
            except Exception:  # noqa: BLE001
                return None
            if event.event_type != keyboard.KEY_DOWN:
                return None
            return self._norm(event.name)
        return "q"

    @staticmethod
    def _norm(name: str) -> str:
        name = (name or "").lower()
        aliases = {
            "up": "up", "down": "down", "enter": "enter",
            "esc": "esc", "escape": "esc", "tab": "tab",
            "backspace": "backspace", "space": "space",
            # control characters produced by msvcrt.getwch()
            "\r": "enter", "\n": "enter",
            "\x1b": "esc", "\t": "tab", "\x08": "backspace",
            " ": "space", "\x7f": "backspace",
        }
        if name in aliases:
            return aliases[name]
        if len(name) == 1:
            return name
        return name


def _enable_utf8():
    """Make stdout/stderr UTF-8 so box/marker glyphs render on legacy consoles."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass


def main():
    _enable_utf8()
    try:
        SetxTui().run()
    except KeyboardInterrupt:
        _restore_console_mode()
        sys.exit(130)
    except Exception:  # noqa: BLE001
        _restore_console_mode()
        raise


if __name__ == "__main__":
    main()