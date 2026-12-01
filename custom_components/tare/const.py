"""Constants for Tare."""

DOMAIN = "tare"

SUBENTRY_PERSON = "person"

CONF_SEX = "sex"
CONF_BIRTH_DATE = "birth_date"
CONF_HEIGHT_CM = "height_cm"
CONF_AVATAR = "avatar"
CONF_SCALE_USER_ID = "scale_user_id"

#: The name the device advertises. Anything other than CF577 was added by hand and is untested.
CONF_MODEL = "model"

SEX_MALE = "male"
SEX_FEMALE = "female"

#: Body-composition variant of the algorithm. 5 = CF577_2, confirmed against the scale's own screen.
PRODUCT = 5

#: Do not reconnect more often than this; the scale advertises continuously while awake.
MIN_SYNC_INTERVAL_SECONDS = 20
#: Give a weigh-in time to finish before connecting: a connected scale streams a reading instead of
#: storing it, and a streamed reading we are not listening for is lost.
SETTLE_SECONDS = 45

STORE_VERSION = 1
