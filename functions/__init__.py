r"""move-windows step modules.

Each module describes planned behavior. For the 0.2.0 wizard core the top-level
entrypoints support a DRY_RUN mode: instead of doing real work (which is not
implemented and must never run on the box), they log what they WOULD do through
the shared logger, so the wizard is exercisable end-to-end on a non-Windows box.

Modules:
  backup   - capture user data, app inventory, settings, drivers, browser keys
  restore  - reapply files, settings, apps, app data, browser sessions
  browsers - seamless browser-session transfer (the headline feature)
  apps     - winget export/import + Store/Appx inventory + unmatched list
  unattend - generate autounattend.xml for the hands-off install
  drivers  - export and reinject device drivers
"""

# When True, entrypoint stubs log their planned action instead of running it.
# Default True: nothing is implemented yet, so real execution must not happen.
DRY_RUN = True

# Logger callback: set by the wizard's job runner. Defaults to print.
_LOG = print


def set_log(fn):
    """Install the logger the dry-run stubs write to."""
    global _LOG
    _LOG = fn or print


def dry(msg: str):
    """Log a message. Prefix [dry-run] only while DRY_RUN is True.

    Looks up this module's DRY_RUN at call time so `functions.DRY_RUN = False`
    is honoured even if the caller imported `dry` earlier.
    """
    prefix = "[dry-run] " if DRY_RUN else ""
    _LOG(f"{prefix}{msg}")
    return (f"dry-run: {msg}" if DRY_RUN else msg)
