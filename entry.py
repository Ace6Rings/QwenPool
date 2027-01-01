#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Single stable source/frozen executable dispatcher for Qwen Pool."""
import sys
import pool

def main(argv=None):
    args=list(sys.argv[1:] if argv is None else argv)
    if not args or args[0]=="worker-desktop":
        import desktop_worker
        desktop_worker.main()
        return 0
    if args[0]=="pairing-info":
        import pairing_info
        sys.argv=[sys.argv[0],*args[1:]]
        pairing_info.main();return 0
    if args[0]=="demo-model":
        import demo_model
        return demo_model.main(args[1:])
    if args[0]=="launch-harness":
        import onboarding
        return onboarding.main(args[1:])
    if args[0]=="generate-key":
        import dedicated_key
        return dedicated_key.main(args[1:])
    if args[0]=="enroll":
        import enrollment
        return enrollment.main(args[1:])
    if args[0]=="coordinated":
        import coordinated_ui
        return coordinated_ui.main(args[1:])
    if args[0]=="managed-profile":
        import managed_engine
        return managed_engine.profile_main(args[1:])
    if args[0]=="doctor":
        import setup_doctor
        return setup_doctor.main(args[1:])
    if args[0]=="--version":
        print("Qwen Pool "+pool.VERSION);return 0
    return pool.main(args)

if __name__=="__main__":raise SystemExit(main())
