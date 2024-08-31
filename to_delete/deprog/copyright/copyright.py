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

colourCode = 0
print('Input Colour Code: ')
print('Type in {} for {}'.format(0, 'Black'))
print('Type in {} for {}'.format(1, 'White'))
print('Type in {} for {}'.format(2, 'Dark Blue'))
print('Type in {} for {}'.format(3, 'Light Blue'))
print('Type in {} for {}'.format(4, 'Dark Green'))
print('Type in {} for {}'.format(5, 'Light Green'))
print('Type in {} for {}'.format(6, 'Yellow'))
print('Type in {} for {}'.format(7, 'Orange'))
print('Type in {} for {}'.format(8, 'Pink'))
print('Type in {} for {}'.format(9, 'Violet'))

while(True):
	colourCode = int(input('Colour Code: '))
	if (colourCode > -1 and colourCode < 10):
		print('\n\n\nProcessing Images:\n')
		break
	else:
		print('Invalid Code entered. Try again!')

colours = {}
colours[0] = [0, 0, 0]
colours[1] = [255, 255, 255]
colours[2] = [255, 0, 0]
colours[3] = [255, 204, 0]
colours[4] = [51, 153, 0]
colours[5] = [0, 255, 0]
colours[6] = [0, 255, 255]
colours[7] = [0, 153, 255]

colours[8] = [102, 0, 255]
colours[9] = [255, 0, 102]

template = cv.imread('metadata/template.png', 1)
template = cv.cvtColor(template, cv.COLOR_BGR2GRAY)
template = template / 255.
pure_whites = template > 0.7
template[pure_whites] = 1
trow, tcol = template.shape
markers = template == 1
markers = np.invert(markers)


for root, dirs, files in os.walk("input", topdown=False):
	for name in dirs:
		dir_path = 'output/' + os.path.join(root, name)[6:]
		os.makedirs(dir_path)

for root, dirs, files in os.walk("input", topdown=False):
	for name in files:
		name = name.lower()
		full_path = os.path.join(root, name)[6:]
		if not (name.lower().endswith('.gif') or name.lower().endswith('.jpeg') or name.lower().endswith('.jpg') or name.lower().endswith('.png') or name.lower().endswith('.bmp') or name.lower().endswith('.tif')):
			continue
		img = cv.imread('input/' + full_path)
		exif = get_exif('input/' + full_path)
		access_timestamp = os.path.getatime('input/' + full_path)
		mod_timestamp = os.path.getmtime('input/' + full_path)
		create_timestamp = os.path.getctime('input/' + full_path)
		print(full_path)
		# process image
		
		imr, imc, _ = img.shape


		if tcol > 0.15 * imc:
			scale = (0.15 * imc) / tcol
			# cv.imshow('temp1', template)
			template2 = cv.resize(template , (int(scale*tcol), int(scale*trow)))
			trowi, tcoli = template2.shape
			markersi = template2 == 1
			markersi = np.invert(markersi)
			template2[markersi] = 1


		else:
			trowi = trow
			tcoli = tcol
			markersi = markers.copy()

		cpy = img[-trowi:,-tcoli:, :]
		cpy[markersi, :] = colours[colourCode]
		img[-trowi:,-tcoli:, :] = cpy

		cv.imwrite('output/' + full_path, img, [int(cv.IMWRITE_JPEG_QUALITY), 95])
		set_exif('output/' + full_path[:-4] + '.jpg', exif)
		os.utime('output/' + full_path[:-4] + '.jpg', (access_timestamp, mod_timestamp))
		setctime('output/' + full_path[:-4] + '.jpg', create_timestamp)

print('\n\n\nMark Added Sucessfully!')
time.sleep(1.2)