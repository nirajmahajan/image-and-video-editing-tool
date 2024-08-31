import numpy as np
import cv2 as cv
import os
import time
import datetime
from win32_setctime import setctime
from PIL import Image
import matplotlib.pyplot as plt
import sys
sys.path.append('..')
from utils.metaio import get_exif, set_exif
from utils.image_utils import check_valid_image, read_image_from_path

def get_secs(t):
	return (t-datetime.datetime(1970,1,1)).total_seconds()

if not os.path.isdir('./input'):
	print('Input Folder not present')
	os._exit(-1)

if os.path.isdir('./output'):
	os.system('rmdir /Q /S output')
	
os.mkdir('output')

date = int(input('Date: ').strip())
month = int(input('Month: ').strip())
year = int(input('Year: ').strip())
# year = 2021

for root, dirs, files in os.walk("input", topdown=False):
	for name in dirs:
		dir_path = 'output/' + os.path.join(root, name)[6:]
		os.makedirs(dir_path)

for root, dirs, files in os.walk("input", topdown=False):
	for name in files:
		full_path = os.path.join(root, name)[6:]
		print(full_path, flush = True)
		if not check_valid_image(name):
			continue
		img = Image.open('input/' + full_path)
		exif = get_exif('input/' + full_path)
		access_timestamp = os.path.getatime('input/' + full_path)
		override = {
						'date': date,
						'month': month,
						'year': year,
					}
		output_path = 'output/' + full_path.rsplit('.',1)[0] + '.jpg'
		img.save(output_path, 'JPEG', quality = 92)
		set_exif(output_path, exif)

print('\n\n\nSet the date to {}/{}/{}'.format(date, month, year))
time.sleep(1.2)