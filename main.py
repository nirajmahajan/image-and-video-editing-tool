import os
import shutil
from utils.image_processing_master import ImageProcessingMaster

from config import config

if __name__ == '__main__':
	if os.path.isdir('./output'):
		shutil.rmtree('./output')
	master = ImageProcessingMaster(config, input_folder = 'input', output_folder = './output')
	master.run_all()