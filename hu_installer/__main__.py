import os
import sys

if __package__:
    from .cli import main
else:  # frozen executable or direct script
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from hu_installer.cli import main

sys.exit(main())
