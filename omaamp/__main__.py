import sys


def _main() -> int:
    if sys.argv[1:2] and sys.argv[1] in ("speaker", "vol", "play", "pause", "toggle", "next", "prev"):
        from .cli import main as cli_main
        return cli_main(sys.argv[1:])
    if sys.argv[1:] == ["soloist-run"]:
        from .soloist_run import main as soloist_main
        return soloist_main()
    if sys.platform == "darwin" and sys.argv[1:2] in (["setup"], ["callguard"]):
        print(f"omaamp {sys.argv[1]} is for Omarchy; on a Mac there is nothing to set up. Just open Omaamp.")
        return 0
    if len(sys.argv) > 1 and sys.argv[1] == "setup":
        from .setup import main as setup_main

        return setup_main(sys.argv[2:])
    if len(sys.argv) > 1 and sys.argv[1] == "doctor":
        from .doctor import main as doctor_main

        return doctor_main(sys.argv[2:])
    if len(sys.argv) > 1 and sys.argv[1] == "callguard":
        from .callguard import main as guard_main

        return guard_main(sys.argv[2:])
    if sys.argv[1:2] in (["update"], ["rollback"], ["uninstall"]):
        from .update import main as update_main

        return update_main(sys.argv[1:])
    if sys.argv[1:] == ["--self-check"]:
        from .selfcheck import main as check_main

        return check_main()
    if len(sys.argv) > 1 and sys.argv[1] in ("--version", "version"):
        from . import __version__

        print(f"omaamp {__version__}")
        return 0
    if "--snapshot" not in sys.argv and "--demo" not in sys.argv:
        from . import update

        update.starting()
    if sys.platform == "darwin":
        from .theme import bundled_mono

        bundled_mono()  # GTK reads the list of fonts once, as it starts
    from .app import main

    code = main()
    if sys.platform == "darwin":
        from . import update

        update.leaving()
    return code


sys.exit(_main())
