import numpy as np
import cv2 as cv
import os
import time
import datetime
import subprocess
import json
from PIL import Image
import sys
sys.path.append('..')
from utils.metaio import get_exif, set_exif
from utils.image_utils import check_valid_image, read_image_from_path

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
		if not check_valid_image(name):
			continue
		input_path = os.path.join('input/', full_path)
		output_path = os.path.join('output/', os.path.basename(name).rsplit('.', 1)[0] + '.jpg')
		img = read_image_from_path(input_path)
		exif = get_exif(input_path)
		print(exif['EXIF:DateTimeOriginal'])
		img.save(output_path, 'JPEG', quality = 75)
		set_exif(output_path, exif)

print('\n\n\nConverted Sucessfully!')
time.sleep(1.2)