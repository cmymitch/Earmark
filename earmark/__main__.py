import multiprocessing
import traceback

from .desktop import complain, main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    try:
        main()
    except Exception as exc:
        traceback.print_exc()
        complain(f"Earmark couldn't start.\n\n{exc}")
        raise SystemExit(1)
