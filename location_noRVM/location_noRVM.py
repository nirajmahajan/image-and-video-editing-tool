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
import exifread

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

if not os.path.isfile('meta.txt'):
	print("meta.txt absent")
	assert(-1)

with open('meta.txt', 'r') as f:
	lines = []
	for num,line in enumerate(f):
		lines.append(line.strip())
	if len(lines) != 4:
		print("Lat long Alt Name missing")
		assert(-1)
	lat = lines[0][4:]
	if lat == '':
		lat = 0.0
	else:
		lat = float(lat)
	longi = lines[1][5:]
	if longi == '':
		longi = 0.0
	else:
		longi = float(longi)
	alt = lines[2][4:]
	if alt == '':
		alt = 0
	else:
		alt = int(alt)
	locname = lines[3][5:]
	multiplier = 0
	if not locname == '':
		locname = locname
		multiplier = 1


colourCode = 1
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
colours[0] = (0, 0, 0)
colours[1] = (255, 255, 255)
colours[2] = (0, 0, 255)
colours[3] = (255, 204, 0)
colours[4] = (51, 153, 0)
colours[5] = (0, 255, 0)
colours[6] = (0, 255, 255)
colours[7] = (0, 153, 255)
colours[8] = (102, 0, 255)
colours[9] = (255, 0, 102)

def get_text_dimensions(text_string, font):
    # https://stackoverflow.com/a/46220683/9263761
    ascent, descent = font.getmetrics()

    text_width = font.getmask(text_string).getbbox()[2]
    text_height = font.getmask(text_string).getbbox()[3] + descent

    return (text_width, text_height)

# def get_dims(thickness, fnt, string):
# 	blank_space = np.zeros((100, 100,3)).astype(np.uint8)
# 	bimg = PIL.Image.fromarray(blank_space)

# 	draw = ImageDraw.Draw(bimg)
# 	topLeftCornerOfText = (0,0)
# 	draw.multiline_text(topLeftCornerOfText, string, font=fnt, fill=(0,0,255), align = "right")
# 	filled_space = np.array(bimg).sum(2)
# 	tlx = 0
# 	tly = 0
# 	brx = 0
# 	bry = 0

# 	indices = (filled_space.sum(0).cumsum() > 0)
# 	tlx = np.arange(indices.shape[0])[indices][0]

# 	indices = (filled_space.sum(1).cumsum() > 0)
# 	tly = np.arange(indices.shape[0])[indices][0]

# 	indices = (np.flip(filled_space.sum(0)).cumsum() > 0)
# 	brx = 10000 - np.arange(indices.shape[0])[indices][0]

# 	indices = (np.flip(filled_space.sum(1)).cumsum() > 0)
# 	bry = 10000 - np.arange(indices.shape[0])[indices][0]

# 	return int(brx-tlx), int(bry-tly)

for root, dirs, files in os.walk("input", topdown=False):
	for name in dirs:
		dir_path = 'output/' + os.path.join(root, name)[6:]
		os.makedirs(dir_path)

for root, dirs, files in os.walk("input", topdown=False):
	for name in files:
		full_path = os.path.join(root, name)[6:]
		if not (name.endswith('.gif') or name.endswith('.jpeg') or name.endswith('.jpg') or name.endswith('.png') or name.endswith('.bmp') or name.endswith('.tif')):
			continue
		pimg = Image.open('input/' + full_path).convert('RGB')
		mod_timestamp = os.path.getmtime('input/' + full_path)
		try:
			with open('input/' + full_path, 'rb') as fh:
				tags = exifread.process_file(fh, stop_tag="EXIF DateTimeOriginal")
				dateTaken = str(tags["EXIF DateTimeOriginal"])
				yeartaken, monthtaken, datetaken = dateTaken.split(' ')[0].split(':')
				yeartaken, monthtaken, datetaken = int(yeartaken), int(monthtaken), int(datetaken)
		except Exception as e:
			dt = datetime.date.fromtimestamp(mod_timestamp)
			yeartaken, monthtaken, datetaken = dt.year, dt.month, dt.day

		exif = get_exif('input/' + full_path)
		access_timestamp = os.path.getatime('input/' + full_path)
		timestamp = str(datetaken) + " " + monthNames[monthtaken-1] + ", " + str(yeartaken)
		create_timestamp = os.path.getctime('input/' + full_path)
		img = np.array(pimg)
		print(full_path)
		# process image

		imr, imc, _ = img.shape

		thickness = (max(imc, imr)//70)+2
		fnt = ImageFont.truetype('arial.ttf', thickness)
		fnt2 = ImageFont.truetype('arial.ttf', int(thickness*1.2))
		crstr = u"\u00a9"
		# lx, ly = get_dims(thickness = thickness, fnt = fnt, string = crstr+"RVM\n"+locname)
		# lxr, lyr = get_text_dimensions(crstr + " RVM", fnt)
		lxr, lyr = 0,0
		lxt, lyt = get_text_dimensions(timestamp, fnt)
		if multiplier == 1:
			lxl, lyl = get_text_dimensions(locname, fnt2)
		else:
			lxl = 0
			lyl = 0
		lx = max(lxl, lxt)
		ly = lyt + lyl
		topLeftCornerOfText = (imc - int(1.1*lx), imr - int(1.1*ly))

		# Blurr
		# cpy = img[-int(1.2*ly):,-int(1.2*lx):, :]
		# for i in range(10):
		# 	cpy = scipy.ndimage.filters.convolve(cpy, np.full((3, 3, 3), 1.0/27))
		# 	cpy = scipy.ndimage.filters.convolve(cpy, np.full((3, 3, 3), 1.0/27))
		# 	cpy = scipy.ndimage.filters.convolve(cpy, np.full((3, 3, 3), 1.0/27))
		# img[-int(1.2*ly):,-int(1.2*lx):, :] = cpy

		pimg = PIL.Image.fromarray(np.uint8(img))

		draw = ImageDraw.Draw(pimg)
		# topLeftCornerOfText = (0,0)
		fontColor = colours[colourCode]
		t0 = topLeftCornerOfText
		t1 = (t0[0] + (lx-lxr)//2, t0[1])
		# draw.text(t1, crstr+" RVM", font=fnt, fill=fontColor, align = "center")
		t0 = (t0[0], t0[1] + lyr)
		if multiplier == 1:
			t1 = (t0[0] + (lx-lxl)//2, t0[1])
			draw.text(t1, locname, font=fnt2, fill=fontColor, align = "center")
			t0 = (t0[0], t0[1] + lyl*1.1)
		t1 = (t0[0] + (lx-lxt)//2, t0[1])
		draw.text(t1, timestamp, font=fnt, fill=fontColor, align = "center")

		# topLeftCornerOfText = (imc-int(tcoli*1.2),thickness+imr-(trowi))
		# fontColor              = colours[colourCode]
		# thickness = (max(imc, imr)//80)+2
		# fnt = ImageFont.truetype('arial.ttf', thickness)
		# str = u"\u00a9"
		# draw.multiline_text(topLeftCornerOfText, , font=fnt, fill=fontColor)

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

		# photo = gpsphoto.GPSPhoto(newpath)
		# info = gpsphoto.GPSInfo((lat, longi), alt = alt)
		# photo.modGPSData(info, newpath)


		os.utime(newpath, (access_timestamp, mod_timestamp))
		setctime(newpath, create_timestamp)

	

print('\n\n\nMark Added Sucessfully!')
time.sleep(1.2)