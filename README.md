This program is intended to isolate certain areas of the touchpad to simulate buttons for windows laptops. There is a customizable menu
that allows some sort of flexibility, such as Resizing buttons, choosing the location of buttons, and choosing what type of buttons you want.
(e.g. middle click button, scroll bar, middle click button with scroll wheel). 

The program works as such:


1) User puts an input on the touchpad
2) Touchpad sends a message which is captured by the program
3) Touches are classified and action is generated
4) Action is injected onto the computer system


To run: Run main.py on a program like VScode or PyCharm. 

Main.py: This controls the entire system.

This program comes with a debug window which shows the location of the virtual buttons, and classifies some touch items (click + drag), click on a button, etc. This is intended to provide a visual input of how the program is working. To run this, run:

main.py --debug

virtual_buttons.py: This controls the logic which classifies a touch as an item.

A touchpad has a coordinate from 0.0 (top left) to bottom right (1,1). This file is given the touches, and then classifies touches based on the location, if it is being held, if it is being dragged, etc. This supports operations such as left click, middle click , right click, scroll (click + drag on virtual button), swipe to move pointer, or detects potential palm actions (ignored). 

This file also has an optionally activated option to block native trackpad events, so we must only use the virtual buttons to do a click or other operation.

touchpad_driver.py- This talks to the Windows API for touchpad

This listens to touches by creating an invisible window to receive input messages from the touchpad at all times. It  also reads the touchpad's specs, such as the physical width and height of the touchpad, the palm detection flags, the x/y coordinate ranges, blocks native trackpad clicks in the areas where the virtual buttons are, and sends mouse events back to the system.

config.py: stores internal settings, which are not able to be modified by the user (e.g. scroll speed) and settings which are able to be modified by the user (e.g. size of virtual buttons). To see more of these settings and what they do, please look at config.py. The configurations here are overwritten by user_config.json.

user_config.json: Configuration file which overwrites config.py in order for the program to remember user settings even if the program is closed entirely.

config_ui.py: This is the ui for the configuration menu, and also a tiny window (when program is operational) so the user can either tweak settings while the program is running, or quit using virtual buttons entirely.

debug_view.py: This contains the UI for visualizing touches, and displaying them on a screen. This view is separate from the window in config_ui.py.


AI Usage Disclaimer:

For this project, coding was done by AI. However, testing, system design, and the creation of various specifications (e.g. the settings menu, the debug view, the virtual button locations) was done manually over a period of time. This README was written manually using AI-generated answers as a guide, however the information was verified manually.
