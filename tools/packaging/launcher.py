"""Keep package-relative imports intact in the frozen entry point."""

from ai_usage_tracker.qtapp.__main__ import main

if __name__ == '__main__':
    raise SystemExit(main())
