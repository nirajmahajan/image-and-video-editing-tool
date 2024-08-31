import numpy as np
import cv2 as cv
import os
import time
import datetime
import exiftool
from win32_setctime import setctime
import rawpy
import subprocess
import json
from PIL import Image

def get_exif(path):
    """
    Get EXIF metadata from an image file.
    
    :param path: Path to the image file.
    :return: A dictionary of EXIF metadata.
    """
    with exiftool.ExifToolHelper() as et:
        metadata = et.get_metadata(path)[0]
        return metadata

def set_exif(path, exif_dict):
    """
    Set EXIF metadata on an image file.
    
    :param path: Path to the image file.
    :param exif_dict: A dictionary of EXIF metadata to set.
    """
    with exiftool.ExifToolHelper() as et:
        # Build the metadata list for exiftool
        metadata = [f'-{key}={value}' for key, value in exif_dict.items() if key.startswith("EXIF") or key.startswith("MAKER")]
        et.execute(*metadata, path)
        
if not os.path.isdir('./input'):
	print('Input Folder not present')
	os._exit(-1)

if os.path.isdir('./output'):
	os.system('rmdir /Q /S output')
	
os.mkdir('output')

for root, dirs, files in os.walk("input", topdown=False):
	for name in dirs:
		dir_path = 'output/' + os.path.join(root, name)[6:]
		os.makedirs(dir_path)

for root, dirs, files in os.walk("input", topdown=False):
	for name in files:
		full_path = os.path.join(root, name)[6:]
		print(full_path)
		name = name.lower()
		if not (
				name.endswith('.gif') or 
				name.endswith('.jpeg') or 
				name.endswith('.jpg') or 
				name.endswith('.png') or 
				name.endswith('.bmp') or 
				name.endswith('.tif') or 
				name.endswith('.heic') or 
				name.endswith('.nef')):
			continue
		if name.endswith('.nef'):
			# Process .NEF files with rawpy
			im_array = rawpy.imread('input/' + full_path).postprocess()
			img = Image.fromarray(im_array)
		else:
			if name.endswith('.heic'):
				from pillow_heif import register_heif_opener
				register_heif_opener()
			img = Image.open('input/' + full_path)
		exif = get_exif('input/' + full_path)
		access_timestamp = os.path.getatime('input/' + full_path)
		mod_timestamp = os.path.getmtime('input/' + full_path)
		create_timestamp = os.path.getctime('input/' + full_path)
		nameonly = '.'.join(full_path.split('.')[:-1])
		img.save('output/' + nameonly + '.jpg')
		set_exif('output/' + nameonly + '.jpg', exif)
		os.utime('output/' + nameonly + '.jpg', (access_timestamp, mod_timestamp))
		setctime('output/' + nameonly + '.jpg', create_timestamp)

print('\n\n\nConverted Sucessfully!')
time.sleep(1.2)