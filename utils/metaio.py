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
        return metadata

def set_exif(path, exif_dict):
    """
    Set EXIF metadata on an image file.
    
    :param path: Path to the image file.
    :param exif_dict: A dictionary of EXIF metadata to set.
    """
    with exiftool.ExifToolHelper() as et:
        # Build the metadata list for exiftool
        metadata = [f'-{key}={value}' for key, value in exif_dict.items() if key.startswith("EXIF") or key.startswith("MAKER")]
        metadata.append('-overwrite_original')
        et.execute(*metadata, path)

def preserve_timestamp(src, dst, override = None):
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