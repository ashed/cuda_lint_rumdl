"""rumdl linter plugin for CudaText with CudaLint integration."""

import difflib
import json
import os
import re
import shutil
import subprocess
import tempfile
from types import MappingProxyType

from . import tomli as tomllib

import cudatext_cmd as cmds
from cuda_lint import Linter
from cudatext import *  # pylint: disable=wildcard-import,unused-wildcard-import
from cudatext import app_proc
from cudax_lib import get_translation

# I18N: Initialize translation for this plugin
_ = get_translation(__file__)  # I18N

# Plural-aware translation. The translation object returned by
# get_translation() is a gettext.NullTranslations subclass, which
# provides ngettext(). Fall back to naive English rules if a future
# CudaText build stops exposing it.
try:
    ngettext = _.ngettext
except AttributeError:
    def ngettext(singular, plural, n):
        return singular if n == 1 else plural

print("rumdl: Plugin initialized")


class Rumdl(Linter):
    """rumdl linter interface for CudaLint framework."""

    DEFAULT_TIMEOUT = 30

    EMPTY_CONFIG = MappingProxyType({
        "ignore": (),
        "select": (),
        "timeout": DEFAULT_TIMEOUT,
    })

    syntax = 'Markdown'
    CONFIG_FILE = 'rumdl.toml'

    DEFAULT_CONFIG = MappingProxyType({
        "timeout": DEFAULT_TIMEOUT,
        "ignore": (
            "MD013",
            "MD033",
            "MD041",
        ),
        ### commented by AlexeyT to show more errors on sample files
        # "select": (
        #     "MD001",
        #     "MD003",
        #     "MD004",
        #     "MD022",
        #     "MD025",
        #     "MD032",
        #     "MD047",
        # ),
    })

    executable = 'rumdl'
    cmd = ('rumdl', 'check', '--output-format=concise', '@')

    regex = (
        r'^.+?:(?P<line>\d+):(?P<col>\d+):\s*'
        r'\[(?P<code>[A-Z]+\d+|[A-Z]+\w*\d*)\]\s*'
        r'(?P<message>.*)'
    )

    _RULE_CODE_PATTERN = re.compile(r'^[A-Z]{1,4}(?:\d+)?$|^ALL$')

    multiline = False
    tempfile_suffix = 'md'

    def __init__(self, view):
        super().__init__(view)

        self.rumdl_path = self._find_executable()
        self.select_codes = ()
        self.ignore_codes = ()
        self.timeout = Rumdl.DEFAULT_TIMEOUT
        if not self.rumdl_path:
            return

        config = self._load_config()
        self.select_codes = config.get('select', [])
        self.ignore_codes = config.get('ignore', [])
        self.timeout = config.get('timeout', Rumdl.DEFAULT_TIMEOUT)

        if not self.ignore_codes and not self.select_codes:
            print(_("rumdl: No config found, using default rules"))
            # block disabled by AlexeyT to see some errors with sample files
            '''
            self.select_codes = [
                'MD001', 'MD011', 'MD024', 'MD025', 'MD042',
                'MD045', 'MD051', 'MD057', 'MD066', 'MD068',
            ]
            self.ignore_codes = []
            '''

        self.executable = self.rumdl_path
        self.cmd = self.build_cmd()
        self._log_status()

    def insert_args(self, cmd):
        """Return the command unchanged (arguments are already built)."""
        return cmd

    @staticmethod
    def which(name: str) -> str:
        """Locate an executable in the system PATH."""
        return shutil.which(name)

    def _find_executable(self):
        """Locate rumdl: system PATH first, then bundled version."""
        if path := shutil.which('rumdl'):
            print(_("rumdl: Found in PATH: {}").format(path))
            return path

        try:
            base = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
            exe = 'rumdl.exe' if os.name == 'nt' else 'rumdl'
            bundled = os.path.join(base, 'tools', 'rumdl', exe)

            if os.path.isfile(bundled):
                print(_("rumdl: Using bundled version: {}").format(bundled))
                return bundled

            print(_("NOTE: rumdl not found in PATH or: {}").format(bundled))
        except (NameError, AttributeError) as e:
            print(_("NOTE: Cannot locate bundled rumdl: {}").format(e))

        return None

    def _load_config(self):
        """Load configuration from TOML config file."""
        path = os.path.join(app_path(APP_DIR_SETTINGS), self.CONFIG_FILE)

        if not os.path.isfile(path):
            return Rumdl.EMPTY_CONFIG.copy()

        try:
            with open(path, "rb") as f:
                config = tomllib.load(f)
        except (OSError, tomllib.TOMLDecodeError) as e:
            print(_("ERROR: Failed to read rumdl config: {}").format(e))
            return Rumdl.EMPTY_CONFIG.copy()

        return self._parse_and_validate_config(config)

    def _validate_rule_code(self, code):
        """Validate rumdl rule code format."""
        return self._RULE_CODE_PATTERN.match(code) is not None

    def _filter_valid_codes(self, codes):
        """Filter and validate rule codes."""
        return [c for c in codes if isinstance(c, str) and self._validate_rule_code(c)]

    def _parse_and_validate_config(self, config):
        """Parse TOML config and map enable/disable to select/ignore."""
        # rumdl TOML uses [global] section with enable/disable keys
        global_cfg = config.get("global", {})
        if not isinstance(global_cfg, dict):
            global_cfg = {}

        # Map rumdl's 'disable' -> plugin's 'ignore'
        ignore = global_cfg.get("disable", [])
        if not isinstance(ignore, list):
            print(_("ERROR: rumdl 'disable' must be array"))
            ignore = []

        # Map rumdl's 'enable' -> plugin's 'select'
        select = global_cfg.get("enable", [])
        if not isinstance(select, list):
            print(_("ERROR: rumdl 'enable' must be array"))
            select = []

        # timeout is a plugin-only setting; read from top-level or global
        timeout = config.get("timeout", Rumdl.DEFAULT_TIMEOUT)
        if not isinstance(timeout, (int, float)) or timeout <= 0:
            print(
                _("NOTE: rumdl - Invalid timeout '{}', "
                "using default: {}").format(timeout, Rumdl.DEFAULT_TIMEOUT)
            )
            timeout = Rumdl.DEFAULT_TIMEOUT

        valid_ignore = self._filter_valid_codes(ignore)
        valid_select = self._filter_valid_codes(select)

        invalid_ignore = [
            c for c in ignore
            if isinstance(c, str) and not self._validate_rule_code(c)
        ]
        if invalid_ignore:
            print(_("NOTE: rumdl - Invalid disable codes: {}").format(invalid_ignore))

        invalid_select = [
            c for c in select
            if isinstance(c, str) and not self._validate_rule_code(c)
        ]
        if invalid_select:
            print(_("NOTE: rumdl - Invalid enable codes: {}").format(invalid_select))

        if valid_ignore:
            print(_("rumdl: Loaded disable codes: {}").format(valid_ignore))
        if valid_select:
            print(_("rumdl: Loaded enable codes: {}").format(valid_select))

        return {
            "ignore": valid_ignore,
            "select": valid_select,
            "timeout": timeout,
        }

    def build_cmd(self, cmd=None):  # pylint: disable=unused-argument
        """Build command with enable/disable flags.

        Uses temporary file approach (@) instead of stdin.
        """
        cmd = [
            self.rumdl_path,
            "--color", "never",
            "check",
            "--output-format=concise",
        ]

        # rumdl uses --enable (not --select) and --disable (not --ignore)
        if self.select_codes:
            cmd.extend(["--enable", ",".join(self.select_codes)])

        if self.ignore_codes:
            cmd.extend(["--disable", ",".join(self.ignore_codes)])

        cmd.append("@")

        print(_("rumdl: Command: {}").format(' '.join(cmd)))
        return tuple(cmd)



    def _log_status(self):
        """Print diagnostic information."""
        ignore_count = len(self.ignore_codes)
        select_count = len(self.select_codes)

        status = []
        if select_count:
            status.append(
                ngettext(
                    "{} enabled rule",
                    "{} enabled rules",
                    select_count,
                ).format(select_count)
            )
        if ignore_count:
            status.append(
                ngettext(
                    "{} disabled rule",
                    "{} disabled rules",
                    ignore_count,
                ).format(ignore_count)
            )

        status_str = ', '.join(status) if status else _("default rules")
        print(_("rumdl: Active with {}").format(status_str))


    def tmpfile(self, cmd, code, suffix=''):
        """Ensure .md extension for proper rumdl detection."""
        _, ext = os.path.splitext(self.filename)
        return super().tmpfile(cmd, code, ext or '.md')

    def split_match(self, match):
        """Include error code in message display."""
        m, line, col, error, warning, message, near = super().split_match(match)
        code = error or warning
        return (
            m, line, col, error, warning,
            f"[{code}] {message}" if code else message,
            near,
        )

    def run(self, cmd, code):
        """Override to capture and log rumdl summary lines."""
        output = super().run(cmd, code)

        if output:
            for line in output.splitlines():
                if line.startswith('[*] '):
                    print(_("rumdl: {}").format(line))

        return output

    def get_rumdl_version(self):
        """Get rumdl version for diagnostics."""
        if not self.rumdl_path:
            return None

        try:
            result = subprocess.run(
                [self.rumdl_path, "--version"],
                encoding='utf-8',
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None

        if result.returncode == 0 and result.stdout:
            parts = result.stdout.strip().split()
            return parts[-1] if parts else None

        return None


class Command:
    """Menu commands for rumdl plugin."""

    def _get_undo_hotkey(self):
        """Get configured hotkey for Undo command."""
        try:
            items = app_proc(PROC_GET_COMMANDS, "")

            match = next(
                (item for item in items if item["cmd"] == cmds.cCommand_Undo),
                None
            )

            return match.get("key1", "Ctrl+Z") if match else "Ctrl+Z"
        except (AttributeError, KeyError, TypeError):
            return "Ctrl+Z"

    def _reload_current_file(self):
        """Reload the current file from disk.
        CudaText does not expose a reload action; reloading is a command.
        The constant name has changed between versions, so try the known
        names first and fall back to enumerating all commands.
        """

        # Try known command constant names
        for name in ('cmd_FileReopen', 'cCommand_FileReopen',
                    'cmd_Reload', 'cCommand_FileReload'):
            cmd_id = getattr(cmds, name, None)
            if cmd_id is not None:
                ed.cmd(cmd_id)
                return True

        # Fallback: enumerate all commands and match by caption
        try:
            items = app_proc(PROC_GET_COMMANDS, "")
            for item in items:
                caption = item.get("caption", "").lower()
                if ("reopen" in caption or "reload" in caption) \
                        and "file" in caption:
                    ed.cmd(item["cmd"])
                    return True
        except (AttributeError, KeyError, TypeError):
            pass

        return False


    def config(self):
        """Open/create TOML configuration file for rumdl."""
        path = os.path.join(app_path(APP_DIR_SETTINGS), Rumdl.CONFIG_FILE)

        if not os.path.isfile(path):
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)

                cfg = Rumdl.DEFAULT_CONFIG
                lines = [
                    "# rumdl.toml - Configuration for the rumdl linter",
                    "# See https://rumdl.dev/configuration/ for reference",
                    "",
                    "[global]",
                ]

                if cfg.get("select"):
                    lines.append(
                        f'enable = {json.dumps(list(cfg["select"]))}'
                    )
                if cfg.get("ignore"):
                    lines.append(
                        f'disable = {json.dumps(list(cfg["ignore"]))}'
                    )

                if cfg.get("timeout"):
                    lines.append(
                        f'# timeout = {cfg["timeout"]}  # plugin-only setting'
                    )

                lines.append("")

                with open(path, 'w', encoding='utf-8') as f:
                    f.write("\n".join(lines))

                print(_("rumdl: Created default config: {}").format(path))
            except (OSError, PermissionError) as e:
                msg_box(_("Failed to create config:\n{}").format(e),
                        MB_OK | MB_ICONERROR)
                print(_("ERROR: Failed to create rumdl config: {}").format(e))
                return

        if file_open(path):
            print(_("rumdl: Opened config file: {}").format(path))
        else:
            msg_box(
                _("Failed to open config file:\n{}").format(path),
                MB_OK | MB_ICONWARNING,
            )

    def _run_rumdl_capture(self, args, cwd=None):
        """Run rumdl with args, return CompletedProcess or None on error."""
        linter = Rumdl(ed)
        if not linter.rumdl_path:
            msg_box(_("rumdl executable not found!"), MB_OK | MB_ICONERROR)
            return None

        try:
            return subprocess.run(
                [linter.rumdl_path] + args,
                encoding='utf-8',
                capture_output=True,
                text=True,
                timeout=linter.timeout,
                cwd=cwd,
                check=False,
            )
        except subprocess.TimeoutExpired:
            msg_box(_("rumdl timed out (>{})").format(linter.timeout),
                    MB_OK | MB_ICONERROR)
            return None
        except (OSError, ValueError) as e:
            msg_box(_("rumdl failed:\n{}").format(e), MB_OK | MB_ICONERROR)
            return None


    def _get_working_dir(self):
        """Get directory of the current file (or None if unsaved)."""
        filename = ed.get_prop(PROP_FN, '')
        if filename:
            return os.path.dirname(filename)
        return None

    def _show_output(self, title, text):
        """Show output in a dialog (short) or a new tab (long)."""
        text = text.strip()
        if not text:
            msg_box(_("No output from rumdl."), MB_OK | MB_ICONINFO)
            return

        # Short output → dialog box
        if len(text) < 2000 and text.count('\n') < 40:
            msg_box(text, MB_OK | MB_ICONINFO)
            return

        # Long output → open in a new editor tab
        try:
            fd, path = tempfile.mkstemp(suffix='.txt', prefix='rumdl_')
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                f.write(f"# {title}\n\n{text}\n")
            file_open(path)
        except (OSError, PermissionError) as e:
            msg_box(_("Failed to show output:\n{}").format(e),
                    MB_OK | MB_ICONERROR)

    # ------------------------------------------------------------------
    # rumdl config  →  show effective configuration
    # ------------------------------------------------------------------

    def show_effective_config(self):
        """Show merged rumdl configuration (rumdl config)."""
        cwd = self._get_working_dir()
        result = self._run_rumdl_capture(['config'], cwd=cwd)
        if result is None:
            return
        if result.returncode == 0:
            self._show_output(_("rumdl Effective Config"), result.stdout)
        else:
            msg_box(
                _("Failed to get config:\n{}").format(
                    result.stderr or result.stdout),
                MB_OK | MB_ICONERROR,
            )

    # ------------------------------------------------------------------
    # rumdl --version
    # ------------------------------------------------------------------

    def show_version(self):
        """Show rumdl version (rumdl --version)."""
        result = self._run_rumdl_capture(['--version'])
        if result is None:
            return
        if result.returncode == 0:
            self._show_output(_("rumdl Version"), result.stdout)
        else:
            msg_box(
                _("Failed to get version:\n{}").format(
                    result.stderr or result.stdout),
                MB_OK | MB_ICONERROR,
            )


    def _apply_changes_preserving_states(self, old_text, new_text):
        """Apply changes preserving line states using hybrid approach."""
        # pylint: disable=too-many-branches,too-many-statements,too-many-locals
        old_lines = old_text.splitlines(keepends=False)
        new_lines = new_text.splitlines(keepends=False)

        if old_text == new_text:
            print(_("rumdl: Applying changes - No changes (skipped)"))
            return

        carets = ed.get_carets()
        if carets:
            caret_x, caret_y = carets[0][:2]

        ed.action(EDACTION_UNDOGROUP_BEGIN)

        try:
            if len(old_lines) == len(new_lines):
                print(_("rumdl: Applying changes - Fast path ({} lines)").format(
                    len(old_lines)))

                old_states = ed.get_prop(PROP_LINE_STATES)

                line_count = ed.get_line_count()
                last_line_len = ed.get_line_len(line_count - 1)

                ed.replace(
                    0, 0,
                    last_line_len, line_count - 1,
                    new_text
                )

                if old_states and len(old_states) >= len(old_lines):
                    for i, new_line in enumerate(new_lines):
                        if i < len(old_lines) and old_lines[i] == new_line:
                            ed.set_prop(PROP_LINE_STATE, (i, old_states[i]))
                        else:
                            ed.set_prop(PROP_LINE_STATE, (i, LINESTATE_CHANGED))

                return

            print(
                _("rumdl: Applying changes - Slow path "
                  "(Myers diff: {} -> {} lines)").format(
                    len(old_lines), len(new_lines))
            )

            matcher = difflib.SequenceMatcher(None, old_lines, new_lines)
            opcodes = list(matcher.get_opcodes())

            offset = 0

            for tag, i1, i2, j1, j2 in opcodes:
                if tag == 'equal':
                    continue

                adj_i1 = i1 + offset

                if tag == 'replace':
                    for _step in range(i2 - i1):
                        ed.delete(0, adj_i1, 0, adj_i1 + 1)

                    for idx in range(j1, j2):
                        ed.insert(0, adj_i1, new_lines[idx] + '\n')
                        adj_i1 += 1

                    offset += (j2 - j1) - (i2 - i1)

                elif tag == 'delete':
                    for _step in range(i2 - i1):
                        ed.delete(0, adj_i1, 0, adj_i1 + 1)

                    offset -= (i2 - i1)

                elif tag == 'insert':
                    for idx in range(j1, j2):
                        ed.insert(0, adj_i1, new_lines[idx] + '\n')
                        adj_i1 += 1

                    offset += (j2 - j1)

            if new_text.endswith('\n'):
                last_line_idx = ed.get_line_count() - 1
                last_line_text = ed.get_text_line(last_line_idx)
                last_line_len = ed.get_line_len(last_line_idx)

                ed.replace(
                    0, last_line_idx,
                    last_line_len, last_line_idx,
                    last_line_text + '\n',
                )

        finally:
            if carets:
                new_line_count = ed.get_line_count()
                if caret_y >= new_line_count:
                    caret_y = new_line_count - 1

                new_line_len = ed.get_line_len(caret_y)
                caret_x = min(caret_x, new_line_len)

                ed.set_caret(caret_x, caret_y)

            ed.action(EDACTION_UPDATE)
            ed.action(EDACTION_UNDOGROUP_END)

    # ------------------------------------------------------------------
    # rumdl check .   →  lint current directory, report issues
    # ------------------------------------------------------------------

    def check_directory(self):
        """Run rumdl check on the directory of the current file."""
        linter = Rumdl(ed)
        if not linter.rumdl_path:
            msg_box(_("rumdl executable not found!"), MB_OK | MB_ICONERROR)
            return

        cwd = self._get_working_dir()
        if cwd is None:
            msg_box(_("Please save the file first."), MB_OK | MB_ICONWARNING)
            return

        args = ['check', '--output-format=concise']
        if linter.select_codes:
            args.extend(['--enable', ','.join(linter.select_codes)])
        if linter.ignore_codes:
            args.extend(['--disable', ','.join(linter.ignore_codes)])
        args.append('.')

        result = self._run_rumdl_capture(args, cwd=cwd)
        if result is None:
            return

        output = result.stdout.strip()
        if result.returncode == 0 and not output:
            msg_status(_("rumdl: No issues found"))
        else:
            self._show_output(_("rumdl Check Results"),
                              output or result.stderr)

    # ------------------------------------------------------------------
    # rumdl check --fix .   →  lint + auto-fix current directory
    # ------------------------------------------------------------------

    def check_directory_fix(self):
        """Run rumdl check --fix on the directory of the current file."""
        linter = Rumdl(ed)
        if not linter.rumdl_path:
            msg_box(_("rumdl executable not found!"), MB_OK | MB_ICONERROR)
            return

        cwd = self._get_working_dir()
        if cwd is None:
            msg_box(_("Please save the file first."), MB_OK | MB_ICONWARNING)
            return

        # Confirm before modifying files on disk
        if msg_box(
            _("Apply fixes to all Markdown files in:\n{}\n\n"
              "This will modify files on disk. Continue?").format(cwd),
            MB_YESNO | MB_ICONQUESTION,
        ) != ID_YES:
            return

        args = ['check', '--fix']
        if linter.select_codes:
            args.extend(['--enable', ','.join(linter.select_codes)])
        if linter.ignore_codes:
            args.extend(['--disable', ','.join(linter.ignore_codes)])
        args.append('.')

        result = self._run_rumdl_capture(args, cwd=cwd)
        if result is None:
            return

        # Reload current file in case it was among those fixed
        # Only reload when the buffer has no unsaved changes, otherwise
        # the user would silently lose edits.
        if ed.get_prop(PROP_MODIFIED):
            msg_status(_(
            "rumdl: File changed on disk — reload manually to see fixes"
        ))
        else:
            self._reload_current_file()


        output = result.stdout.strip()
        if output:
            self._show_output(_("rumdl Check --fix Results"), output)
        else:
            msg_status(_("rumdl: Fixes applied"))

    # ------------------------------------------------------------------
    # rumdl fmt --diff   →  preview formatting changes without writing
    # ------------------------------------------------------------------


    def format_preview(self):
        """Show diff of what rumdl fmt would change (rumdl fmt --diff)."""
        linter = Rumdl(ed)
        if not linter.rumdl_path:
            msg_box(_("rumdl executable not found!"), MB_OK | MB_ICONERROR)
            return

        code = ed.get_text_all()

        cmd = [linter.rumdl_path, 'fmt', '--diff', '--stdin']
        if linter.select_codes:
            cmd.extend(['--enable', ','.join(linter.select_codes)])
        if linter.ignore_codes:
            cmd.extend(['--disable', ','.join(linter.ignore_codes)])
        cmd.extend(['--stdin-filename', ed.get_prop(PROP_FN, '') or 'untitled.md'])

        try:
            result = subprocess.run(
                cmd,
                encoding='utf-8',
                input=code,
                capture_output=True,
                text=True,
                timeout=linter.timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            msg_box(
                _("rumdl fmt --diff timed out (>{})").format(linter.timeout),
                MB_OK | MB_ICONERROR,
            )
            return
        except (OSError, ValueError) as e:
            msg_box(_("rumdl fmt --diff failed:\n{}").format(e),
                    MB_OK | MB_ICONERROR)
            return

        diff_output = result.stdout.strip()
        if diff_output:
            self._show_output(_("rumdl fmt --diff"), diff_output)
        else:
            msg_status(_("rumdl: Already formatted"))


    def fix_file(self):
        """Run rumdl check --fix on current buffer (safe fixes only)."""
        self._fix_file(unsafe=False)


    def _fix_file(self, unsafe=False):  # pylint: disable=unused-argument
        """Run rumdl check --fix on current buffer (non-destructive, supports undo)."""
        linter = Rumdl(ed)
        if not linter.rumdl_path:
            msg_box(_("rumdl executable not found!"), MB_OK | MB_ICONERROR)
            return

        code = ed.get_text_all()

        cmd = [linter.rumdl_path, 'check', '--fix', '--stdin']

        # rumdl uses --enable/--disable, not --select/--ignore
        if linter.select_codes:
            cmd.extend(['--enable', ','.join(linter.select_codes)])
        if linter.ignore_codes:
            cmd.extend(['--disable', ','.join(linter.ignore_codes)])

        cmd.extend(
            ['--stdin-filename', ed.get_prop(PROP_FN, '') or 'untitled.md']
        )

        try:
            result = subprocess.run(
                cmd,
                encoding='utf-8',
                input=code,
                capture_output=True,
                text=True,
                timeout=linter.timeout,
                check=False,
            )

            if result.returncode in (0, 1):
                fixed_code = result.stdout

                if result.stderr and (
                    "invalid-syntax" in result.stderr
                    or "Failed to parse" in result.stderr
                ):
                    msg_status(
                        _("rumdl: File has syntax errors - cannot apply fixes")
                    )
                elif fixed_code and fixed_code != code:
                    self._apply_changes_preserving_states(code, fixed_code)
                    hotkey = self._get_undo_hotkey()
                    msg_status(_("rumdl: Applied fixes ({} to undo)").format(hotkey))
                else:
                    msg_status(_("rumdl: No fixes needed"))
            else:
                msg_status(
                    _("rumdl --fix error: {}").format(result.stderr or result.stdout)
                )

        except subprocess.TimeoutExpired:
            msg_box(
                _("rumdl --fix timed out (>{})").format(linter.timeout),
                MB_OK | MB_ICONERROR,
            )
        except (OSError, ValueError) as e:
            msg_box(_("rumdl --fix failed:\n{}").format(e),
                    MB_OK | MB_ICONERROR)

    def format_file(self):
        """Run rumdl fmt on current buffer (non-destructive, supports undo)."""
        linter = Rumdl(ed)
        if not linter.rumdl_path:
            msg_box(_("rumdl executable not found!"), MB_OK | MB_ICONERROR)
            return

        code = ed.get_text_all()

        cmd = [linter.rumdl_path, 'fmt', '--stdin']

        # rumdl fmt accepts --enable/--disable too
        if linter.select_codes:
            cmd.extend(['--enable', ','.join(linter.select_codes)])
        if linter.ignore_codes:
            cmd.extend(['--disable', ','.join(linter.ignore_codes)])

        cmd.extend(
            ['--stdin-filename', ed.get_prop(PROP_FN, '') or 'untitled.md']
        )

        try:
            result = subprocess.run(
                cmd,
                encoding='utf-8',
                input=code,
                capture_output=True,
                text=True,
                timeout=linter.timeout,
                check=False,
            )

            if result.returncode == 0:
                formatted_code = result.stdout

                if formatted_code and formatted_code != code:
                    self._apply_changes_preserving_states(code, formatted_code)
                    hotkey = self._get_undo_hotkey()
                    msg_status(_("rumdl: Formatted ({} to undo)").format(hotkey))
                else:
                    msg_status(_("rumdl: Already formatted"))
            else:
                if result.stderr and (
                    "invalid-syntax" in result.stderr
                    or "Failed to parse" in result.stderr
                ):
                    msg_status(
                        _("rumdl: File has syntax errors - cannot format")
                    )
                else:
                    msg_status(
                        _("rumdl format error: {}").format(
                            result.stderr or result.stdout)
                    )

        except subprocess.TimeoutExpired:
            msg_box(
                _("rumdl format timed out (>{})").format(linter.timeout),
                MB_OK | MB_ICONERROR,
            )
        except (OSError, ValueError) as e:
            msg_box(_("rumdl format failed:\n{}").format(e),
                    MB_OK | MB_ICONERROR)

    def help(self):
        """Display plugin help."""
        linter = Rumdl(ed)
        version_info = ""
        if linter.rumdl_path:
            version = linter.get_rumdl_version()
            if version:
                version_info = _("INSTALLED VERSION:\nrumdl {}\n\n").format(version)

        msg_box(
            _("rumdl Linter for CudaText\n\n"
              "FEATURES:\n"
              "- Auto-detection (PATH or bundled)\n"
              "- Configurable rules (TOML)\n"
              "- Support for enable/disable patterns\n"
              "- Multi-platform support\n"
              "- Diagnostic logging\n"
              "- Severity differentiation (error, warning, info)\n\n"
              "CONFIGURATION:\n"
              "Access via: Options > Settings-plugins > rumdl > Config\n"
              "- timeout: Subprocess timeout in seconds "
              "(default: {})\n"
              "- disable: Rule codes to disable\n"
              "- enable: Rule codes to enable\n"
              "Uses TOML format with [global] section\n\n"
              "PROJECT CONFIG (optional):\n"
              "rumdl automatically reads pyproject.toml or rumdl.toml\n"
              "from your project directory\n\n"
              "RULE SELECTION:\n"
              "- Specific codes: MD001, MD013, etc.\n"
              "- All rules: ALL\n\n"
              "INSTALLATION:\n"
              "- Windows: Download rumdl.exe from releases\n"
              "- Linux: curl -LsSf "
              "https://github.com/rvben/rumdl/blob/main/scripts/rumdl-action.sh | sh\n"
              "- macOS: brew install rumdl\n\n"
              "{}\n"
              "DOCUMENTATION:\n"
              "https://github.com/rvben/rumdl/docs/").format(
                  Rumdl.DEFAULT_TIMEOUT,
                  version_info),
            MB_OK | MB_ICONINFO,
        )
