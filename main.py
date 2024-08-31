import os
import time
import shutil
import tkinter as tk
from tkinter import messagebox
from utils.image_processing_master import ImageProcessingMaster

from utils.UI import ConfigUI

def show_alert_message(found_no_date):
    # Create a root window, but keep it hidden
    root = tk.Tk()
    root.withdraw()  # Hide the root window

    # Show the message box
    if found_no_date:
    	messagebox.showinfo("ATTENTION! Images without date taken found!", "Images with empty 'Date Taken' field were found and were moved to the ./no_date folder from the ./input folder.\nPress 'OK' only if you understand this")
    else:
    	messagebox.showinfo("Processing Complete", "The image processing is complete")

    
    # Destroy the root window after the user acknowledges
    root.destroy()

if __name__ == '__main__':
	app = ConfigUI()
	app.mainloop()

	if os.path.isdir('./no_date'):
		set_files = set(os.listdir('./no_date'))
	else:
		set_files = set()
	
	if app.config_valid:
		config = app.get_config()
	else:
		print("Configuration was not valid or was not submitted.")

	if os.path.isdir('./output'):
		shutil.rmtree('./output')
	master = ImageProcessingMaster(config, input_folder = 'input', output_folder = './output')
	master.run_all()

	if set(os.listdir('./no_date')) != set_files:
		show_alert_message(True)
	else:
		show_alert_message(False)