import sys


def main():
    if sys.platform != "win32":
        print("This program only works on Windows.")
        return 1

    # Imported here, not at the top: the driver loads Windows-only DLLs and
    # would crash on import anywhere else, before the check above could run.
    import config

    arguments = sys.argv[1:]

    if "--debug" in arguments:
        config.DEBUG = True

    if "--trace" in arguments:
        config.TRACE = True
        config.DEBUG = True

    if "--block-clicks" in arguments:
        config.BLOCK_NON_VIRTUAL_CLICKS = True

    if "--no-ui" not in arguments:
        from config_ui import prompt_initial_config
        if not prompt_initial_config():
            print("Setup cancelled.")
            return 0

    from touchpad_driver import TouchpadDriver

    try:
        driver = TouchpadDriver()
    except ValueError as error:
        print(f"\nConfiguration error in config.py:\n{error}")
        return 2

    debug_view = None
    if "--debug" in arguments:
        from debug_view import DebugTouchpadWindow
        debug_view = DebugTouchpadWindow(driver.engine)
        debug_view.start()

    exit_code = 0

    try:
        driver.start()

    except KeyboardInterrupt:
        print("\nStopping virtual touchpad buttons...")

    except Exception as error:
        print("\nERROR:")
        print(error)
        exit_code = 1

    finally:
        driver.stop()  # safe to call twice; always releases held buttons
        if debug_view is not None:
            debug_view.stop()

    return exit_code


if __name__ == "__main__":
    sys.exit(main())