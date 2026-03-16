"""
DualSync Launcher
Sets up environment variables needed for Tkinter to work correctly,
then launches the DualSync application.
"""

import os
import sys
from pathlib import Path

# Set up error logging for debugging
def setup_error_logging():
    """Log any errors to a file for debugging bundled EXE."""
    if getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS'):
        # Running from bundled EXE - log to file
        log_file = Path(sys._MEIPASS) / "dualsync_error.log"
        try:
            sys.stderr = open(str(log_file), 'w')
        except:
            pass

setup_error_logging()

# Set up Tcl/Tk environment BEFORE any tkinter imports
def setup_tcl_tk():
    """Configure Tcl/Tk paths for both development and bundled exe environments."""
    if getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS'):
        # Running as bundled exe
        bundle_dir = Path(sys._MEIPASS)
        tk_data_dir = bundle_dir / "_tk_data"
        
        tcl_lib = tk_data_dir / "tcl8.6"
        tk_lib = tk_data_dir / "tk8.6"
        
        print(f"DEBUG: Bundle dir: {bundle_dir}", file=sys.stderr) if hasattr(sys, 'stderr') else None
        print(f"DEBUG: Tcl lib exists: {tcl_lib.exists()}", file=sys.stderr) if hasattr(sys, 'stderr') else None
        print(f"DEBUG: Tk lib exists: {tk_lib.exists()}", file=sys.stderr) if hasattr(sys, 'stderr') else None
        
        if tcl_lib.exists():
            os.environ['TCL_LIBRARY'] = str(tcl_lib)
        if tk_lib.exists():
            os.environ['TK_LIBRARY'] = str(tk_lib)
    else:
        # Running as script from source
        python_path = Path(sys.prefix)
        tcl_lib = python_path / "tcl" / "tcl8.6"
        tk_lib = python_path / "tcl" / "tk8.6"
        
        if tcl_lib.exists():
            os.environ['TCL_LIBRARY'] = str(tcl_lib)
        if tk_lib.exists():
            os.environ['TK_LIBRARY'] = str(tk_lib)

# Call setup before importing main
setup_tcl_tk()

# Now import and run main
if __name__ == "__main__":
    try:
        from main import main
        main()
    except Exception as e:
        print(f"ERROR: {e}", file=sys.stderr) if hasattr(sys, 'stderr') else None
        import traceback
        traceback.print_exc(file=sys.stderr) if hasattr(sys, 'stderr') else traceback.print_exc()
        raise
