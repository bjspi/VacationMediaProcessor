"""Small subprocess helpers for external media tools."""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import tempfile
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from string import Template
from threading import Lock
from typing import IO

from .i18n import tr
from .logging_config import get_logger

LOGGER = get_logger(__name__)
_ACTIVE_PROCESSES: set[subprocess.Popen[str]] = set()
_ACTIVE_PROCESSES_LOCK = Lock()

# When the app runs without a console (pythonw / .lnk launch on Windows), every
# child console tool (ffprobe, exiftool, ffmpeg, taskkill) would otherwise pop up
# its own black CMD window. CREATE_NO_WINDOW suppresses that. No-op off Windows.
NO_WINDOW_CREATIONFLAGS: int = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0

_SW_SHOWNORMAL = 1

# A GUI tool that is gone after this many seconds most likely failed to start.
_QUICK_EXIT_SECONDS = 2.0
_QUICK_EXIT_LOG_CHARS = 4000

# Enough for the reason, short enough for a message; the log has more of it.
_REPORTED_STDERR_CHARS = 600

_UTF8_FILE_NAMES = ("-charset", "filename=utf8")


@dataclass(slots=True)
class ProcessResult:
    """Captured process execution result."""

    args: list[str]
    returncode: int
    stdout: str
    stderr: str


class ExternalToolError(RuntimeError):
    """Raised when an external tool exits with a failing status."""


def register_process(proc: subprocess.Popen[str]) -> None:
    """Track a child process so the GUI can abort it on shutdown."""
    with _ACTIVE_PROCESSES_LOCK:
        _ACTIVE_PROCESSES.add(proc)


def unregister_process(proc: subprocess.Popen[str]) -> None:
    """Stop tracking a child process once it finished."""
    with _ACTIVE_PROCESSES_LOCK:
        _ACTIVE_PROCESSES.discard(proc)


def active_process_count() -> int:
    """Return the number of tracked external processes."""
    with _ACTIVE_PROCESSES_LOCK:
        return len(_ACTIVE_PROCESSES)


def kill_active_processes() -> int:
    """Forcefully stop all tracked external processes."""
    with _ACTIVE_PROCESSES_LOCK:
        processes = list(_ACTIVE_PROCESSES)
    killed = 0
    for proc in processes:
        try:
            if proc.poll() is not None:
                continue
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                    creationflags=NO_WINDOW_CREATIONFLAGS,
                )
            else:
                proc.kill()
            killed += 1
        except Exception:
            LOGGER.exception("Failed to kill external process pid=%s", proc.pid)
    return killed


def resolve_executable(value: str) -> str | None:
    """Resolve an executable from an absolute path or PATH lookup."""
    candidate = Path(value).expanduser()
    if candidate.exists() and candidate.is_file():
        return str(candidate.resolve())
    found = shutil.which(value)
    return found


def tool_failure(executable: str, code: int, stderr: str) -> ExternalToolError:
    """Return the error for a failed tool in its own words; the whole command is only in the log."""
    return ExternalToolError(
        tr("{tool} ist fehlgeschlagen (Code {code}): {reason}").format(
            tool=Path(executable).stem, code=code, reason=stderr.strip()[-_REPORTED_STDERR_CHARS:]
        )
    )


def run_process(
    args: list[str], *, check: bool = True, stdin_lines: Sequence[str] = (), folder: Path | None = None
) -> ProcessResult:
    """Run a process and capture text output.

    ``stdin_lines`` are sent as UTF-8 text, one per line, and logged with the command.
    ``folder`` is where the process starts.
    """
    command = shlex.join((*args, *stdin_lines))
    LOGGER.info("Running external process: %s", command)
    try:
        proc = subprocess.Popen(
            args,
            cwd=folder,
            stdin=subprocess.PIPE if stdin_lines else None,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
    except OSError:
        LOGGER.exception("External process could not be started: %s", command)
        raise
    register_process(proc)
    try:
        stdout, stderr = proc.communicate("\n".join(stdin_lines) if stdin_lines else None)
    finally:
        unregister_process(proc)
    LOGGER.info("External process finished with return code %s", proc.returncode)
    if stderr:
        LOGGER.info("External process stderr: %s", stderr.strip()[:4000])
    result = ProcessResult(
        args=args,
        returncode=proc.returncode,
        stdout=stdout,
        stderr=stderr,
    )
    if check and proc.returncode != 0:
        LOGGER.error("External process failed (%s): %s", proc.returncode, command)
        raise tool_failure(args[0], proc.returncode, stderr)
    return result


def run_exiftool(
    args: list[str], *next_commands: list[str], check: bool = True, config: Path | None = None
) -> ProcessResult:
    """Run ExifTool (``args[0]``) with the remaining arguments as a UTF-8 argfile.

    ``next_commands`` run one after the other in the same process, as starting ExifTool
    takes longer than most edits. ``config`` defines more tags. ExifTool only accepts it on
    the command line, so it starts in the folder of that file and gets just the name; all
    other paths have to be absolute then.

    Windows hands ExifTool its command line in the ANSI code page, so folders such as
    "Český Krumlov" cannot be opened and "Österreich" is reported back garbled. An
    argfile is read as UTF-8 and is not subject to the command-line length limit.
    """
    executable, *arguments = args
    lines = [*_UTF8_FILE_NAMES, *arguments]
    for command in next_commands:
        lines.extend(["-execute", *_UTF8_FILE_NAMES, *command])
    configuration = ["-config", config.name] if config is not None else []
    folder = config.parent if config is not None else None
    return run_process([executable, *configuration, "-@", "-"], check=check, stdin_lines=lines, folder=folder)


def _visible_window_startupinfo() -> subprocess.STARTUPINFO | None:  # type: ignore[name-defined]
    """Ask Windows to show a launched GUI tool normally; other systems need nothing."""
    if os.name != "nt":
        return None
    startupinfo = subprocess.STARTUPINFO()  # type: ignore[attr-defined]
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW  # type: ignore[attr-defined]
    startupinfo.wShowWindow = _SW_SHOWNORMAL
    return startupinfo


def expand_command_template(template: str, *, source: Path, target: Path) -> list[str]:
    """Expand a diff-tool command template into argv parts."""
    rendered = Template(template).safe_substitute(source=str(source), target=str(target))
    args = shlex.split(rendered, posix=os.name != "nt")
    return [part.strip('"') for part in args]


def command_template_error(template: str, *, source: Path | None = None, target: Path | None = None) -> str | None:
    """Return a user-facing validation error for a command template, if any."""
    source = source or Path("source")
    target = target or Path("target")
    try:
        args = expand_command_template(template, source=source, target=target)
    except ValueError as exc:
        return tr("Die Vorlage kann nicht geparst werden: {error}").format(error=exc)
    if not args:
        return tr("Die Vorlage ist leer.")
    executable = args[0]
    candidate = Path(executable).expanduser()
    if candidate.exists() and candidate.is_dir():
        return tr("Der erste Teil der Vorlage ist ein Ordner, keine ausführbare Datei:\n{path}").format(path=candidate)
    resolved = resolve_executable(executable)
    if resolved is None and (candidate.is_absolute() or "\\" in executable or "/" in executable):
        return tr("Die ausführbare Datei wurde nicht gefunden:\n{executable}").format(executable=executable)
    return None


def launch_command_template(template: str, *, source: Path, target: Path) -> subprocess.Popen[bytes]:
    """Launch a diff-tool template as a detached process."""
    args = expand_command_template(template, source=source, target=target)
    if not args:
        raise ExternalToolError("Diff tool command template resolved to an empty command.")
    error = command_template_error(template, source=source, target=target)
    if error is not None:
        LOGGER.warning("Invalid command template: %r", error)
        raise ExternalToolError(error)
    resolved = resolve_executable(args[0])
    cwd = None
    if resolved is not None:
        executable_path = Path(resolved)
        args[0] = str(executable_path)
        cwd = str(executable_path.parent)
    command_text = shlex.join(args)
    LOGGER.info("Launching command template: %s cwd=%s", command_text, cwd)
    # The system deletes this file as soon as VMP and the tool have closed it.
    output = tempfile.TemporaryFile()  # noqa: SIM115 - the watching thread closes it
    try:
        proc = subprocess.Popen(
            args, cwd=cwd, startupinfo=_visible_window_startupinfo(), stdout=output, stderr=subprocess.STDOUT
        )
    except OSError as exc:
        output.close()
        LOGGER.exception("Command template could not be launched: %s", command_text)
        raise ExternalToolError(tr("Diff tool konnte nicht gestartet werden:\n{error}").format(error=exc)) from exc
    LOGGER.info("Command template launched pid=%s", proc.pid)
    watch = threading.Thread(target=_log_quick_exit, args=(proc, command_text, output), daemon=True)
    watch.start()
    return proc


def _log_quick_exit(proc: subprocess.Popen[bytes], command_text: str, output: IO[bytes]) -> None:
    """Log what a diff tool printed if it closes right away, which usually means an error."""
    with output:
        try:
            returncode = proc.wait(timeout=_QUICK_EXIT_SECONDS)
        except subprocess.TimeoutExpired:
            return
        output.seek(0)
        text = output.read().decode("utf-8", errors="replace").strip()
    LOGGER.warning(
        "Command template exited shortly after launch returncode=%s command=%s output=%s",
        returncode,
        command_text,
        text[-_QUICK_EXIT_LOG_CHARS:],
    )


def launch_gui_tool(executable: str, extra_args: list[str] | None = None) -> subprocess.Popen[bytes]:
    """Launch a helper GUI application (XnConvert, XnView, ...) detached.

    ``executable`` must already be resolved to an existing binary. Raises
    ``OSError`` when the process cannot be started; callers present that to the
    user. Shared by the main window and the settings dialog so the Windows
    STARTUPINFO handling lives in exactly one place.
    """
    executable_path = Path(executable)
    command: list[str] = [str(executable_path), *(extra_args or [])]
    LOGGER.info("Launching GUI tool command=%s cwd=%s", command, executable_path.parent)
    return subprocess.Popen(
        command,
        cwd=str(executable_path.parent),
        startupinfo=_visible_window_startupinfo(),
    )
