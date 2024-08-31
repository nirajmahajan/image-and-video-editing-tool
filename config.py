import time
config = {}


########################################################################################################
########################################################################################################
# Either None or a decimal > 0 and < 1
config["resize"] = None
########################################################################################################

assert(
    isinstance(config['resize'], float) or
        (config['resize'] is None)
)
if isinstance(config['resize'], float):
    assert(
        (config['resize'] > 0) or 
        (config['resize'] <= 1)
    )


########################################################################################################
########################################################################################################
# Either None or an integer > 0 and < 75
# 75 is No compression
config["compress"] = None
########################################################################################################

assert(
    isinstance(config['compress'], int) or
        (config['compress'] is None)
)
if isinstance(config['compress'], int):
    assert(
        (config['compress'] > 0) or 
        (config['compress'] <= 75)
    )


config["add_text"] = {
########################################################################################################
########################################################################################################
# colour can be [black, white, blue, light_blue, dark_green, green, yellow, orange, pink, violet]
    "colour": 'blue', 
    "add_rvm": True,
    "add_rvm_contains_copyright": False,
    "add_location": "Khardanda",
    "add_date": True,
    "self_add_date": False,
    "set_date_if_absent": "21:05:2020"
########################################################################################################
}
if (config["add_text"]["self_add_date"] and config["add_text"]["add_date"]):
    print("In the config file : self_add_date and add_date should not both be True")
    time.sleep(5)
assert not (config["add_text"]["self_add_date"] and config["add_text"]["add_date"])
assert isinstance(config["add_text"]["add_rvm"], bool)
assert isinstance(config["add_text"]["add_date"], bool)
assert isinstance(config["add_text"]["add_location"], str) or config["add_text"]["add_location"] is None

########################################################################################################
########################################################################################################
config["add_frame"] = False
########################################################################################################
assert isinstance(config["add_frame"], bool)
