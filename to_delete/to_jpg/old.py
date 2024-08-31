import numpy as np
import cv2 as cv
import os
import time
import datetime
from win32_setctime import setctime
import piexif
import rawpy
from PIL import Image

def get_exif(path):
	if path.endswith('.heic'):
		import pillow_heif
		heif_file = pillow_heif.read_heif(path)
		dictionary=heif_file.info
		exif=dictionary['exif']
	else:
		img =  Image.open(path)
		exif = img._getexif()
	if exif:
		return exif
	return {}

def set_exif(path,exif_dict):
	img = Image.open(path)
	exif_bytes = piexif.dump(exif_dict)
	img.save(path, "jpeg", exif = exif_bytes)


def copy_file_times(src, dest):
    access_time = os.path.getatime(src)
    modification_time = os.path.getmtime(src)
    creation_time = os.path.getctime(src)
    os.utime(dest, (access_time, modification_time))
    setctime(dest, creation_time)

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
				name.lower().endswith('.gif') or 
				name.lower().endswith('.jpeg') or 
				name.lower().endswith('.jpg') or 
				name.lower().endswith('.png') or 
				name.lower().endswith('.bmp') or 
				name.lower().endswith('.tif') or 
				name.lower().endswith('.heic') or 
				name.lower().endswith('.nef')
			):
			continue
		
		if name.lower().endswith('.nef'):
			im_array = rawpy.imread(f'input/{full_path}').postprocess()
			img = Image.fromarray(im_array)
		else:
			if name.lower().endswith('.heic'):
				from pillow_heif import register_heif_opener
				register_heif_opener()
			img = Image.open('input/' + full_path)
		exif = get_exif('input/' + full_path)

		nameonly = '.'.join(full_path.split('.')[:-1])
		output_path = 'output/' + nameonly + '.jpg'
		img.save(output_path, 'JPEG')
		set_exif(output_path, exif)
		copy_file_times('input/' + full_path, output_path)
		
print('\n\n\nConverted Sucessfully!')
time.sleep(1.2)