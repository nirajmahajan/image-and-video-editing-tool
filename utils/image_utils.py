import os
import rawpy
import numpy as np
from PIL import Image
import pillow_heif
from pillow_heif import register_heif_opener

def check_valid_image(name):
    if (
            name.lower().endswith('.gif') or 
            name.lower().endswith('.jpeg') or 
            name.lower().endswith('.jpg') or 
            name.lower().endswith('.png') or 
            name.lower().endswith('.bmp') or 
            name.lower().endswith('.tif') or 
            name.lower().endswith('.tiff') or 
            name.lower().endswith('.nef') or 
            name.lower().endswith('.heic') or 
            name.lower().endswith('.heif') or 
            name.lower().endswith('.webp') or 
            name.lower().endswith('.mp')
        ):
        return True
    else:
        return False

def read_image_from_path(path):
    assert os.path.exists(path), f"{path} does not exists"
    if path.lower().endswith('.nef'):
        img = Image.fromarray(rawpy.imread(path).postprocess())
    else:
        if path.lower().endswith('.heic'):
            from pillow_heif import register_heif_opener
            register_heif_opener()
            data = np.asarray(pillow_heif.open_heif(path))
            return Image.fromarray(data)

        img = Image.open(path)
    return img