import numpy as np
import PIL
from PIL import Image
from PIL import Image
from PIL import ImageDraw
from PIL import ImageFont
import os
import time
import scipy
import scipy.ndimage
from win32_setctime import setctime
import piexif
from GPSPhoto import gpsphoto
import datetime

monthNames = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
  "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"
]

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

for root, dirs, files in os.walk("input", topdown=False):
	for name in dirs:
		dir_path = 'output/' + os.path.join(root, name)[6:]
		os.makedirs(dir_path)

for root, dirs, files in os.walk("input", topdown=False):
	for name in files:
		full_path = os.path.join(root, name)[6:]
		if not (name.endswith('.gif') or name.endswith('.jpeg') or name.endswith('.jpg') or name.endswith('.png') or name.endswith('.bmp') or name.endswith('.tif')):
			continue
		exif = get_exif('input/' + full_path)
		access_timestamp = os.path.getatime('input/' + full_path)
		mod_timestamp = os.path.getmtime('input/' + full_path)
		dt = datetime.datetime.fromtimestamp(mod_timestamp)
		timestamp = str(dt.day) + " " + monthNames[dt.month-1] + ", " + str(dt.year)
		create_timestamp = os.path.getctime('input/' + full_path)
		pimg = Image.open('input/' + full_path).convert('RGB')
		img = np.array(pimg)
		print(full_path)
		# process image

		imr, imc, _ = img.shape

		newpath = 'output/' + full_path
		newpath = newpath.split('.')
		newpath[-1] = '.jpg'
		ans = ''
		for p in newpath:
			ans += p
		newpath = ans

		img = np.array(pimg)
		imr, imc, _ = img.shape
		padr = imr//300+2
		padc = imc//300+2
		padr = max(padr, padc)
		padc = max(padr, padc)
		img2 = (255*np.ones((imr+4*padr, imc+4*padc, 3))).astype(np.uint8)
		img2[:padr,:] = 0
		img2[-padr:,:] = 0
		img2[:,:padc] = 0
		img2[:,-padc:] = 0
		img2[padr*2:padr*2+imr,padc*2:padc*2+imc] = img
		pimg = Image.fromarray(img2)
		pimg.save(newpath, quality = 95, subsampling = 0)

		set_exif(newpath, exif)

		os.utime(newpath, (access_timestamp, mod_timestamp))
		setctime(newpath, create_timestamp)

	

print('\n\n\nFrame Added Sucessfully!')
time.sleep(1.2)