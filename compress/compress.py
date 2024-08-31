import numpy as np
import cv2 as cv
import os
import math
import time
import datetime
from win32_setctime import setctime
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

scale = 0.5
while (scale > 92 or scale < 0 or (not isinstance(scale, int))):
	scale = float(input('Scale Factor (int 0-92): '))
	if math.ceil(scale)  == scale:
		scale = int(scale)

for root, dirs, files in os.walk("input", topdown=False):
	for name in dirs:
		dir_path = 'output/' + os.path.join(root, name)[6:]
		os.makedirs(dir_path)

for root, dirs, files in os.walk("input", topdown=False):
	for name in files:
		full_path = os.path.join(root, name)[6:]
		print(full_path, flush = True)
		name = name.lower()
		if not (name.lower().endswith('.gif') or name.lower().endswith('.jpeg') or name.lower().endswith('.jpg') or name.lower().endswith('.png') or name.lower().endswith('.bmp') or name.lower().endswith('.tif')):
			continue
		img = Image.open('input/' + full_path)
		exif = get_exif('input/' + full_path)
		output_path = 'output/' + full_path.rsplit('.',1)[0] + '.jpg'
		img.save(output_path, 'JPEG', quality = scale)
		set_exif(output_path, exif)
		preserve_timestamp('input/' + full_path, output_path)
		

print('\n\n\nResized Sucessfully!')
time.sleep(1.2)