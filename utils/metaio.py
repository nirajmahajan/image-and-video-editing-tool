import os
import exiftool
from win32_setctime import setctime

def get_exif(path):
    """
    Get EXIF metadata from an image file.
    
    :param path: Path to the image file.
    :return: A dictionary of EXIF metadata.
    """
    with exiftool.ExifToolHelper() as et:
        metadata = et.get_metadata(path)[0]
        metadata = {key:value for key,value in metadata.items() if 
                                            key.lower().startswith('exif:') or 
                                            key.lower().startswith('makernotes:') or 
                                            key.lower().startswith('xmp:') or 
                                            key.lower().startswith('composite:')
                                }
        return metadata

def set_exif(path, exif_dict):
    """
    Set EXIF metadata on an image file.
    
    :param path: Path to the image file.
    :param exif_dict: A dictionary of EXIF metadata to set.
    """
    with exiftool.ExifToolHelper() as et:
        # Build the metadata list for exiftool
        metadata = [f'-{key}={value}' for key, value in exif_dict.items()]
        metadata.append('-overwrite_original')
        print(path)
        et.execute(*metadata, path)

def preserve_timestamp(src, dst, date_taken, override = None):
    access_timestamp = os.path.getatime(src)
    if override is None:
        mod_timestamp = os.path.getmtime(src)
        create_timestamp = os.path.getctime(src)
    else:
        date = override['date']
        month = override['month']
        year = override['year']
        mod_timestamp = get_secs(datetime.datetime(year, month, date))
        create_timestamp = get_secs(datetime.datetime(year, month, date))
    os.utime(dst, (access_timestamp, access_timestamp))
    # setctime(dst, create_timestamp)
    setctime(dst, mod_timestamp)

def get_month_names():
    return ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
                  "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"
                ]

def get_colour_dict():
    colours = {}
    colours['black'] = (0, 0, 0)
    colours['white'] = (255, 255, 255)
    colours['blue'] = (0, 0, 255)
    colours['light_blue'] = (255, 204, 0)
    colours['dark_green'] = (51, 153, 0)
    colours['green'] = (0, 255, 0)
    colours['yellow'] = (0, 255, 255)
    colours['orange'] = (0, 153, 255)
    colours['pink'] = (102, 0, 255)
    colours['violet'] = (255, 0, 102)
    return colours