# setx-tui

A colorful, full-screen front-end for the Windows **`setx`** command. Browse,
edit, and delete user and system environment variables without typing long
`setx` command lines.

![scope](https://img.shields.io/badge/platform-Windows-blue) ![python](https://img.shields.io/badge/python-3.8%2B-green)

## Features

- **Arrow-key navigation** through every variable with a highlighted selection.
- **ENTER** to edit a variable's **name and value** in an inline form.
- **D** to delete a variable, with an explicit **Y/N confirmation** step.
- **S** to switch between **User** and **System** scopes. Switching to System
  from a non-elevated session triggers a **UAC elevation prompt** and relaunches
  elevated (required to write system variables).
- **Colorful, informational UI** (built with [`rich`](https://github.com/Textualize/rich),
  *not* `textual`): scope banner, privilege indicator, live status line, and a
  help panel.
- **Verbose error checking**: every write is performed with `setx` and then
  **verified by reading the value back**; success, mismatch, and failure are all
  reported in the status line.

## Requirements

- Windows 10/11
- Python 3.8+
- Packages: `rich` (`keyboard` is not needed on Windows — `msvcrt` from the
  standard library handles all input)

**Dependencies are installed automatically.** On first run the app checks for
`rich` and pip-installs it if missing. If the install fails (e.g. no internet),
it prints the exact manual command to run.

You can still install it yourself if you prefer:

```bash
pip install rich
```

## Run

```bash
python setx_tui.py           # start in User scope
python setx_tui.py --system  # start in System scope (triggers UAC if not elevated)
```

Or double-click **`run.bat`**.

## Build a standalone EXE

Run `build.bat` to compile `setx-tui.py` into a single self-contained executable using PyInstaller. PyInstaller is installed automatically if not present.

```bat
build.bat
```

The output is placed at `dist\setx-tui.exe`. No Python installation is needed to run it.

## Controls

| Key        | Action                                   |
|------------|------------------------------------------|
| `↑` / `↓`  | Move the highlight                       |
| `A`        | Add a new variable (name + value)        |
| `ENTER`    | Edit selected variable (name + value)    |
| `D`        | Delete selected variable (confirm Y/N)   |
| `S`        | Switch User ⇄ System scope (may elevate) |
| `R`        | Refresh the list                         |
| `Q` / `ESC`| Quit (ESC also cancels edit/confirm)     |

The help panel sits at the top so the variable list uses the full width.
Rendering is event-driven (redraws only on input) to avoid screen flicker.

In the **edit** form: `TAB` switches between Name and Value fields,
`ENTER` saves, `ESC` cancels.

## How it works

- **Reads** come from the registry (read-only), which is exactly where `setx`
  stores variables:
  - User → `HKCU\Environment`
  - System → `HKLM\SYSTEM\CurrentControlSet\Control\Session Manager\Environment`
  (`setx` itself cannot read values, so reads use the registry / Win32 API.)
- **Writes** go through `setx` (`setx NAME VALUE`, or `setx /M NAME VALUE` for
  system scope), then are verified by read-back.
- **Deletes** use `reg delete` against the same key, because `setx` has no delete
  verb (`setx NAME ""` leaves an empty variable behind rather than removing it).

## Notes & limitations

- `setx` truncates values at **1024 characters**; the app warns if you exceed it.
- Changes apply to **new** processes only. Already-open applications keep their
  old environment until restarted.
- System-scope writes require administrator rights; the app requests elevation
  automatically when needed.