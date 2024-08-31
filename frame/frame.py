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
import datetime

import sys
sys.path.append('..')
from utils.metaio import get_exif, set_exif, preserve_timestamp

monthNames = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
  "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"
]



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
		if not (name.lower().endswith('.gif') or name.lower().endswith('.jpeg') or name.lower().endswith('.jpg') or name.lower().endswith('.png') or name.lower().endswith('.bmp') or name.lower().endswith('.tif')):
			continue
		exif = get_exif('input/' + full_path)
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
		pimg.save(newpath, 'JPEG', quality = 92, subsampling = 0)

		set_exif(newpath, exif)

		preserve_timestamp('input/' + full_path, newpath)
	

print('\n\n\nFrame Added Sucessfully!')
time.sleep(1.2)