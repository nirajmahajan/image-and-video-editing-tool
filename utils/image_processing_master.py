import numpy as np
import cv2 as cv
import os
import time
import glob
import datetime
import subprocess
import json
import shutil
import PIL
import multiprocessing
from tqdm import tqdm
from PIL import Image
from PIL import ImageDraw
from PIL import ImageFont
import sys
sys.path.append('..')
from utils.metaio import get_exif, set_exif, get_colour_dict, get_month_names
from utils.image_utils import check_valid_image, read_image_from_path

def get_text_dimensions(text_string, font):
    # https://stackoverflow.com/a/46220683/9263761
    ascent, descent = font.getmetrics()

    text_width = font.getmask(text_string).getbbox()[2]
    text_height = font.getmask(text_string).getbbox()[3] + descent

    return (text_width, text_height)


class ImageProcessingMaster(object):
    """docstring for ImageProcessingMaster"""
    def __init__(self, 
                        config,
                        input_folder = './input', 
                        output_folder = './output', 
                        no_date_folder = './no_date', 
                ):
        
        super(ImageProcessingMaster, self).__init__()
        
        self.config = config
        self.input_folder = input_folder
        self.output_folder = output_folder
        self.no_date_folder = no_date_folder
        self.fetch_all_inputs()
        assert os.path.isdir(self.input_folder), f"{self.input_folder} doesn't exist"
        self.resize = self.config['resize']
        self.compress = self.config['compress']
        self.add_frame = self.config['add_frame']
        self.monthNames = get_month_names()
        self.colours = get_colour_dict()

    def fetch_all_inputs(self):
        all_files = [x.replace('\\', '/') for x in glob.glob(os.path.join(self.input_folder, '**', '*'), recursive=True)]
        self.list_of_images = [os.path.relpath(x, self.input_folder) for x in all_files 
                                    if 
                                        os.path.isfile(x) and
                                        check_valid_image(x)
                                ]

        print(f"{len(self.list_of_images)} Image{'' if len(self.list_of_images) == 1 else 's'} to process")

    def apply_resize(self, img):
        scale_factor = self.resize
        width, height = img.size
        new_width, new_height = int(width*scale_factor), int(height*scale_factor)
        assert new_width > 0, f"New Image width = {width} for scale_factor = {scale_factor}, original width = {width}"
        assert new_height > 0, f"New Image height = {height} for scale_factor = {scale_factor}, original height = {height}"
        img = img.resize((new_width, new_height), resample = PIL.Image.BICUBIC)
        return img

    def apply_text(self,img, date_taken):
        if self.config["add_text"]["add_location"] == "":
            self.config["add_text"]["add_location"] = None
        elif self.config["add_text"]["add_location"] == False:
            self.config["add_text"]["add_location"] = None

        if self.config['add_text']['add_date']:
            try:
                yeartaken, monthtaken, datetaken = date_taken.split(' ')[0].split(':')
                yeartaken, monthtaken, datetaken = int(yeartaken), int(monthtaken), int(datetaken)
            except Exception as e:
                return None, None
            timestamp = str(datetaken) + " " + self.monthNames[monthtaken-1] + ", " + str(yeartaken)
            forced_date_for_exif = None
        elif self.config['add_text']['force_add_date']:
            datetaken, monthtaken, yeartaken = self.config['add_text']['force_add_date_value'].split(':')
            forced_date_for_exif = f"{yeartaken}:{monthtaken}:{datetaken} 00:00:00.00"
            yeartaken, monthtaken, datetaken = int(yeartaken), int(monthtaken), int(datetaken)
            timestamp = str(datetaken) + " " + self.monthNames[monthtaken-1] + ", " + str(yeartaken)
        else:
            forced_date_for_exif = None
                

        imc, imr = img.size

        thickness = (max(imc, imr)//70)+2
        fnt = ImageFont.truetype('arial.ttf', thickness)
        fnt2 = ImageFont.truetype('arial.ttf', int(thickness*1.2))
        if self.config['add_text']["add_rvm_contains_copyright"]:
            crstr = u"\u00a9"
        else:
            crstr = ""

        if self.config["add_text"]["add_rvm"]:
            lxr, lyr = get_text_dimensions(crstr + " RVM", fnt)
        else:
            lxr, lyr = 0,0
        if self.config["add_text"]["add_date"] or self.config['add_text']['force_add_date']:
            lxt, lyt = get_text_dimensions(timestamp, fnt)
        else:
            lxt, lyt = 0,0
        if self.config["add_text"]["add_location"] is not None:
            lxl, lyl = get_text_dimensions(self.config["add_text"]["add_location"], fnt2)
        else:
            lxl, lyl = 0,0
        lx = max(lxl, lxt, lxr) + int(np.mean([lxl, lxt, lxr])/3)
        ly = lyt + lyl + lyr + int(max(lyt, lyl, lyr)/2)
        if lyt == 0 and lyl == 0:
            ly += lyr//2
            lx += lxr//2
        topLeftCornerOfText = (imc - int(1.1*lx), imr - int(1.1*ly))

        draw = ImageDraw.Draw(img)
        fontColor = self.colours[self.config["add_text"]['colour'].lower()]
        t0 = topLeftCornerOfText
        t1 = (t0[0] + (lx-lxr)//2, t0[1])
        if self.config["add_text"]["add_rvm"]:
            draw.text(t1, crstr+" RVM", font=fnt, fill=fontColor, align = "center")
        t0 = (t0[0], t0[1] + lyr)
        t1 = (t0[0] + (lx-lxl)//2, t0[1])
        if self.config["add_text"]["add_location"] is not None:
            draw.text(t1, self.config["add_text"]["add_location"], font=fnt2, fill=fontColor, align = "center")
        t0 = (t0[0], t0[1] + lyl*1.1)
        t1 = (t0[0] + (lx-lxt)//2, t0[1])
        if self.config["add_text"]["add_date"] or self.config['add_text']['force_add_date']:
            draw.text(t1, timestamp, font=fnt, fill=fontColor, align = "center")

        return img, forced_date_for_exif
        
    def apply_frame(self,img):
        original_width, original_height = img.size
        x = (min(original_width, original_height) // 300) + 2
    
        # Calculate new size
        new_width = original_width + 4 * x
        new_height = original_height + 4 * x
        
        # Create a new image with the new size
        img = np.array(img)
        new_img = np.zeros((new_height, new_width, *img.shape[2:]))
        # Create a white layer
        new_img[:,:x] = 255
        new_img[:,-x:] = 255
        new_img[:x,:] = 255
        new_img[-x:,:] = 255
        
        # Paste the original image in the center of the new image
        new_img[2*x:-2*x,2*x:-2*x] = img
        img = Image.fromarray(new_img.astype(np.uint8))
        return img
    
    def run_on_one(self, idx):
        assert idx < len(self.list_of_images), f"Index ({idx}) out of bounds for list of images of length ({len(self.list_of_images)})"
        curr_image_path = os.path.join(self.input_folder, self.list_of_images[idx])
        curr_output_path = os.path.join(self.output_folder, self.list_of_images[idx]).replace('\\', '/')
        curr_output_path = curr_output_path.rsplit('.', 1)[0] + '.jpg'
        os.makedirs(os.path.dirname(curr_output_path), exist_ok = True)
        exif = get_exif(curr_image_path)
        date_taken = exif.get('EXIF:DateTimeOriginal', None)
        img = read_image_from_path(curr_image_path)

        img, forced_date_for_exif = self.apply_text(img, date_taken)

        if forced_date_for_exif is not None:
            exif['EXIF:ModifyDate'] = forced_date_for_exif
            exif['EXIF:DateTimeOriginal'] = forced_date_for_exif
            exif['EXIF:CreateDate'] = forced_date_for_exif
            exif['XMP:CreateDate'] = forced_date_for_exif
            exif['XMP:DateCreated'] = forced_date_for_exif
            exif['XMP:ModifyDate'] = forced_date_for_exif
            exif['XMP:DateTimeOriginal'] = forced_date_for_exif
            exif['Composite:SubSecModifyDate'] = forced_date_for_exif
            exif['Composite:SubSecCreateDate'] = forced_date_for_exif
            exif['Composite:SubSecDateTimeOriginal'] = forced_date_for_exif

        if img is None:
            no_date_path = os.path.join(self.no_date_folder, self.list_of_images[idx])
            os.makedirs(os.path.dirname(no_date_path), exist_ok = True)
            shutil.move(curr_image_path, no_date_path)
            return

        if self.add_frame:
            img = self.apply_frame(img)

        if self.resize is not None:
            img = self.apply_resize(img)

        if self.compress is not None:
            compression_factor = self.compress
            assert compression_factor > 0 and compression_factor < 76, f"compression_factor should be in (0,75] | Given {compression_factor}"
            assert isinstance(compression_factor, int), f"compression_factor should be an int  | Given {type(compression_factor)}"
        else:
            compression_factor = 75

        if img.mode == 'RGBA':
            img = img.convert('RGB')
        img.save(curr_output_path, 'JPEG', quality = compression_factor)
        set_exif(curr_output_path, exif)


    def run_all(self):
        if self.config['num_procs'] == 1:
            for i in tqdm(range(len(self.list_of_images)), total = len(self.list_of_images)):
                self.run_on_one(i)
        else:
            num_processes = min(self.config['num_procs'], len(self.list_of_images))
            print(f"Using {num_processes} processes")
            
            with multiprocessing.Pool(num_processes) as pool:
                # Wrap `run_on_one` with `tqdm` to show progress
                list(tqdm(pool.imap_unordered(self.run_on_one, range(len(self.list_of_images))), total=len(self.list_of_images)))