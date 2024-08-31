import numpy as np
import cv2 as cv
import os
import time
import datetime
import rawpy
import subprocess
import json
from PIL import Image
import sys
sys.path.append('..')
from utils.metaio import get_exif, set_exif, preserve_timestamp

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
				name.lower().endswith('.nef')):
			continue
		if name.lower().endswith('.nef'):
			# Process .NEF files with rawpy
			im_array = rawpy.imread('input/' + full_path).postprocess()
			img = Image.fromarray(im_array)
		else:
			if name.lower().endswith('.heic'):
				from pillow_heif import register_heif_opener
				register_heif_opener()
			img = Image.open('input/' + full_path)
		exif = get_exif('input/' + full_path)
		nameonly = '.'.join(full_path.split('.')[:-1])
		img.save('output/' + nameonly + '.jpg', 'JPEG', quality = 92)
		set_exif('output/' + nameonly + '.jpg', exif)
		preserve_timestamp('input/' + full_path, 'output/' + nameonly + '.jpg')

print('\n\n\nConverted Sucessfully!')
time.sleep(1.2)