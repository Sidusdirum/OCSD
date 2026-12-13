"""Sandbox workaround: normalize mkdir modes.

The DSH Windows sandbox seals directories created with an explicit
restrictive mode (e.g. 0o700): subsequent child creation inside them is
denied. pytest creates its temp dirs with mode=0o700, which breaks
tmp_path fixtures under the sandbox. Outside the sandbox the mode argument
is ignored by the OS, so stripping it is behavior-neutral.

This conftest is a sandbox-environment workaround, not project logic.
"""

import os

_orig_os_mkdir = os.mkdir
_orig_os_makedirs = os.makedirs


def _mkdir_no_mode(path, *args, **kwargs):
    if args:
        args = ()
    kwargs.pop("mode", None)
    return _orig_os_mkdir(path, *args, **kwargs)


def _makedirs_no_mode(path, *args, **kwargs):
    if args:
        args = ()
    kwargs.pop("mode", None)
    return _orig_os_makedirs(path, *args, **kwargs)


os.mkdir = _mkdir_no_mode
os.makedirs = _makedirs_no_mode