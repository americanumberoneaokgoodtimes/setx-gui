# Changelog

## [1.0.1] - 2026-12-16

### Added
- `build.bat`: compiles `setx-tui.py` into a standalone `dist\setx-tui.exe` using PyInstaller (`--onefile --console`, bundles `rich`). Installs PyInstaller automatically if missing.
- README section documenting the build step.

### Changed
- Edit panel: active field (NAME or VALUE) now shows a colored background highlight (`on green` / `on yellow`) and a block cursor `█` at the insertion point. Inactive field is dimmed. The redundant "Field:" indicator row has been removed.
