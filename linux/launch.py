# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Linux entry point for the coordinator release, including servers without Tk."""
from pathlib import Path
import sys

base = Path(__file__).resolve().parent
sys.path[:0] = [str(base / 'app'), str(base)]
import pilot


def main(role, mode):
    if role in ('check', 'local'):
        sys.argv = ['pilot.py', role]
        return pilot.main()
    pilot.integrity()
    if mode == 'gui':
        import tkinter as tk
        try:
            root = tk.Tk()
        except tk.TclError:
            print('Display unavailable. Continuing in the terminal.', file=sys.stderr)
        else:
            if role == 'coordinator':
                import hub_ui
                hub_ui.Dashboard(root)
            else:
                import devices_ui
                devices_ui.Devices(root, role)
            root.mainloop()
            return 0
    import console
    return console.main(role)


if __name__ == '__main__':
    try:
        sys.exit(main(*sys.argv[1:]))
    except (OSError, RuntimeError, ValueError, pilot.pool.PoolError) as exc:
        sys.exit(f'QwenPool stopped. {exc}')
    except (KeyboardInterrupt, EOFError):
        print('Session closed.')
