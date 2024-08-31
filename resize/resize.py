import numpy as np
import cv2 as cv
import os
import time
import datetime
from win32_setctime import setctime
import piexif
from PIL import Image

def get_exif(path):
	if path.endswith('.heic'):
		import pillow_heif
		heif_file = pillow_heif.read_heif(path)
		dictionary=heif_file.info
		exif=dictionary['exif']
	else:
		img =  Image.open(path)
		exif = img.getexif()
	return exif

def set_exif(path,exif_dict):
	img = Image.open(path)
	img.save(path, "jpeg", exif = exif)

if not os.path.isdir('./input'):
	print('Input Folder not present')
	os._exit(-1)

if os.path.isdir('./output'):
	os.system('rmdir /Q /S output')
	
os.mkdir('output')

scale = 0.5
scale = float(input('Scale Factor: '))

for root, dirs, files in os.walk("input", topdown=False):
	for name in dirs:
		dir_path = 'output/' + os.path.join(root, name)[6:]
		os.makedirs(dir_path)

for root, dirs, files in os.walk("input", topdown=False):
	for name in files:
		full_path = os.path.join(root, name)[6:]
		print(full_path, flush = True)
		name = name.lower()
		if not (name.endswith('.gif') or name.endswith('.jpeg') or name.endswith('.jpg') or name.endswith('.png') or name.endswith('.bmp') or name.endswith('.tif')):
			continue
		img = cv.imread('input/' + full_path)
		exif = get_exif('input/' + full_path)
		access_timestamp = os.path.getatime('input/' + full_path)
		mod_timestamp = os.path.getmtime('input/' + full_path)
		create_timestamp = os.path.getctime('input/' + full_path)
		height, width, _ = img.shape
		img = cv.resize(img , (int(scale*width), int(scale*height)))
		cv.imwrite('output/' + full_path[:-4] + '.jpg', img[:,:,:3], [int(cv.IMWRITE_JPEG_QUALITY), 95])
		set_exif('output/' + full_path[:-4] + '.jpg', exif)
		os.utime('output/' + full_path[:-4] + '.jpg', (access_timestamp, mod_timestamp))
		setctime('output/' + full_path[:-4] + '.jpg', create_timestamp)

print('\n\n\nResized Sucessfully!')
time.sleep(1.2)