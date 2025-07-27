import tkinter as tk
from tkinter import ttk, messagebox
from tkcalendar import DateEntry
from datetime import datetime
import multiprocessing  # Import multiprocessing for CPU count


def is_valid_date_in_past(date_str):
    """
    Check if the given date string in 'dd:mm:yyyy' format is a valid date and is in the past.
    
    Args:
    - date_str (str): Date string in 'dd:mm:yyyy' format.
    
    Returns:
    - bool: True if the date is valid and in the past, False otherwise.
    """
    try:
        # Parse the date string into a datetime object
        date_obj = datetime.strptime(date_str, '%d:%m:%Y')
        
        # Check if the date is in the past
        if date_obj < datetime.now():
            return True
        else:
            return False
        
    except ValueError:
        # The date string is not in the correct format or is not a valid date
        return False

class ConfigUI(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Configuration")
        
        # Initialize config dictionary
        self.config = {
            "resize": None,
            "compress": None,
            "add_text": {
                "colour": 'blue',
                "add_rvm": True,
                "add_rvm_contains_copyright": True,
                "add_location": "",
                "add_date": True,
                "force_add_date": False,
                "force_add_date_value": ""
            },
            "add_frame": True,
            "num_procs": max(1, multiprocessing.cpu_count() - 1)  # Default to CPU count - 1, but at least 1
        }

        self.create_widgets()

    def create_widgets(self):
        # Resize
        tk.Label(self, text="Resize [decimal:(0-1) (empty to skip)]:").grid(row=0, column=0, sticky=tk.W)
        self.resize_entry = tk.Entry(self)
        self.resize_entry.grid(row=0, column=1)
        
        # Compress
        tk.Label(self, text="Compress [integer:(1-75) (empty to skip)]:").grid(row=1, column=0, sticky=tk.W)
        self.compress_entry = tk.Entry(self)
        self.compress_entry.grid(row=1, column=1)

        # Number of Processes
        tk.Label(self, text="Number of Processes:").grid(row=2, column=0, sticky=tk.W)
        self.num_procs_entry = tk.Entry(self)
        self.num_procs_entry.grid(row=2, column=1)
        self.num_procs_entry.insert(0, str(self.config["num_procs"]))  # Set default value

        # Add Text - Colour
        tk.Label(self, text="Text Colour:").grid(row=3, column=0, sticky=tk.W)
        self.colour_entry = ttk.Combobox(self, values=[
            'black', 'white', 'blue', 'light_blue', 'dark_green', 'green',
            'yellow', 'orange', 'pink', 'violet'])
        self.colour_entry.grid(row=3, column=1)
        self.colour_entry.set('white')

        # Add Text - Add RVM
        self.add_rvm_var = tk.BooleanVar(value=False)
        tk.Checkbutton(self, text="Add 'RVM' text", variable=self.add_rvm_var).grid(row=4, column=0, sticky=tk.W)

        # Add Text - Add RVM Contains Copyright
        self.add_rvm_copyright_var = tk.BooleanVar(value=False)
        tk.Checkbutton(self, text="Add the copyright sybmol with the 'RVM' text", variable=self.add_rvm_copyright_var).grid(row=5, column=0, sticky=tk.W)

        # Add Text - Location
        tk.Label(self, text="Location: (leave blank to skip)").grid(row=6, column=0, sticky=tk.W)
        self.location_entry = tk.Entry(self)
        self.location_entry.grid(row=6, column=1)

        # Add Text - Add Date
        self.add_date_var = tk.BooleanVar(value=True)
        tk.Checkbutton(self, text="Add Date Taken (if exists) to Images", variable=self.add_date_var, command = self.toggle_add_date_options).grid(row=7, column=0, sticky=tk.W)

        # Add Text - Self Add Date
        self.force_add_date_var = tk.BooleanVar(value=False)
        tk.Checkbutton(self, text="Force Add Date Taken", variable=self.force_add_date_var, command = self.toggle_force_add_date_options).grid(row=8, column=0, sticky=tk.W)

        # Add Text - Date if Absent (Using DateEntry)
        tk.Label(self, text="Date Taken to add forcefully (dd:mm:yyyy):").grid(row=9, column=0, sticky=tk.W)
        self.date_entry = DateEntry(self, date_pattern='dd:mm:yyyy', format='dd:mm:yyyy')
        self.date_entry.grid(row=9, column=1)

        # Add Frame
        self.add_frame_var = tk.BooleanVar(value=True)
        tk.Checkbutton(self, text="Add Frame", variable=self.add_frame_var).grid(row=10, column=0, sticky=tk.W)

        # Submit Button
        submit_button = tk.Button(self, text="Submit", command=self.submit)
        submit_button.grid(row=11, column=0, columnspan=2)

    def toggle_add_date_options(self):
        """Toggle the state of date-related options to ensure mutual exclusivity."""
        if self.force_add_date_var.get():
            self.force_add_date_var.set(False)
    def toggle_force_add_date_options(self):
        """Toggle the state of date-related options to ensure mutual exclusivity."""
        if self.add_date_var.get():
            self.add_date_var.set(False)
        
    def submit(self):
        # Retrieve values
        try:
            self.config["resize"] = float(self.resize_entry.get()) if self.resize_entry.get() else None
        except ValueError:
            messagebox.showerror("Error", "Invalid value for Resize")
            return
        try:
            self.config["compress"] = int(self.compress_entry.get()) if self.compress_entry.get() else None
        except ValueError:
            messagebox.showerror("Error", "Invalid value for Compress")
            return
        try:
            self.config["num_procs"] = int(self.num_procs_entry.get())
        except ValueError:
            messagebox.showerror("Error", "Invalid value for Number of Processes")
            return
        if self.config['num_procs'] > multiprocessing.cpu_count():
            messagebox.showerror("Error", "Number of Processes more than number of cpu cores")
            return

        self.config["add_text"]["colour"] = self.colour_entry.get()
        self.config["add_text"]["add_rvm"] = self.add_rvm_var.get()
        self.config["add_text"]["add_rvm_contains_copyright"] = self.add_rvm_copyright_var.get()
        self.config["add_text"]["add_location"] = self.location_entry.get()
        self.config["add_text"]["add_date"] = self.add_date_var.get()
        self.config["add_text"]["force_add_date"] = self.force_add_date_var.get()
        self.config["add_text"]["force_add_date_value"] = self.date_entry.get()
        self.config["add_frame"] = self.add_frame_var.get()

        # Validation
        if (self.config["add_text"]["force_add_date"] and self.config["add_text"]["add_date"]):
            messagebox.showerror("Error", "force_add_date and add_date cannot both be True.")
            return

        if self.config['resize'] is not None:
            if not (0 < self.config['resize'] <= 1 and isinstance(self.config['resize'], float)):
                messagebox.showerror("Error", "Resize scale factor must be a decimal between [0,1]")
                return

        if self.config['compress'] is not None:
            if not (1 <= self.config['compress'] <= 75 and isinstance(self.config['compress'], int)):
                messagebox.showerror("Error", "Compression Factor must be an integer between [0,75]")
                return


        assert isinstance(self.config["add_text"]["add_rvm"], bool)
        assert isinstance(self.config["add_text"]["add_date"], bool)
        assert isinstance(self.config["add_text"]["add_location"], str)
        assert isinstance(self.config["add_frame"], bool)

        if self.config["add_text"]["colour"] not in [
            'black', 'white', 'blue', 'light_blue', 'dark_green', 'green',
            'yellow', 'orange', 'pink', 'violet']:
            messagebox.showerror("Error", "Invalid Colour Selected: Choose one from the droplist")
            return

        if self.config["add_text"]["force_add_date"]:
            if not is_valid_date_in_past(self.config["add_text"]["force_add_date_value"]):
                messagebox.showerror("Error", f"{self.config['add_text']['force_add_date_value']} is not a valid date string in the past")
                return


        messagebox.showinfo("Success", "Valid Configuration! Running Postprocessing.")
        # Set the valid configuration flag
        self.config_valid = True
        self.quit()  # Close the window
        self.destroy()

    def get_config(self):
        return self.config

if __name__ == "__main__":
    app = ConfigUI()
    app.mainloop()
