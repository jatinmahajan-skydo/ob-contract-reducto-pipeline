"""City and state words, used by address matching to tell a locality/area word (counts as evidence of the
same place) from a city or state word (shared by every address in the same town, so it proves little).
Single lowercase tokens only. Words that are also common locality words (nagar, new, north, west, uttar)
are deliberately left out. Extend this list freely; it only ever makes the address check stricter."""

STATES = {
    "pradesh", "nadu", "tamil", "bengal", "kerala", "maharashtra", "gujarat", "rajasthan", "punjab", "haryana",
    "karnataka", "telangana", "odisha", "orissa", "bihar", "jharkhand", "assam", "goa", "chhattisgarh",
    "uttarakhand", "uttaranchal", "kashmir", "ladakh", "chandigarh", "puducherry", "pondicherry", "delhi",
    "sikkim", "tripura", "manipur", "meghalaya", "mizoram", "nagaland", "lakshadweep", "andaman", "nicobar",
    "himachal", "arunachal", "andhra", "jammu", "daman", "diu",
}

CITIES = {
    "mumbai", "bombay", "pune", "nagpur", "thane", "nashik", "aurangabad", "navi", "kalyan", "dombivli",
    "vasai", "virar", "kolhapur", "solapur", "amravati", "bengaluru", "bangalore", "mysuru", "mysore",
    "mangaluru", "mangalore", "hubli", "belagavi", "belgaum", "chennai", "madras", "coimbatore", "madurai",
    "tiruchirappalli", "trichy", "salem", "tirunelveli", "erode", "vellore", "hyderabad", "secunderabad",
    "warangal", "vijayawada", "visakhapatnam", "vizag", "guntur", "tirupati", "kochi", "cochin",
    "thiruvananthapuram", "trivandrum", "kozhikode", "calicut", "thrissur", "kolkata", "calcutta", "howrah",
    "durgapur", "asansol", "siliguri", "burdwan", "bardhaman", "ahmedabad", "surat", "vadodara", "baroda",
    "rajkot", "gandhinagar", "bhavnagar", "jamnagar", "jaipur", "jodhpur", "udaipur", "kota", "ajmer",
    "bikaner", "lucknow", "kanpur", "varanasi", "agra", "prayagraj", "allahabad", "meerut", "ghaziabad",
    "noida", "gurgaon", "gurugram", "faridabad", "bareilly", "aligarh", "moradabad", "gorakhpur", "dehradun",
    "haridwar", "ludhiana", "amritsar", "jalandhar", "patiala", "mohali", "panchkula", "shimla", "srinagar",
    "jammu", "bhopal", "indore", "gwalior", "jabalpur", "ujjain", "raipur", "bilaspur", "bhilai", "patna",
    "gaya", "ranchi", "jamshedpur", "dhanbad", "bokaro", "bhubaneswar", "cuttack", "guwahati", "dibrugarh",
    "imphal", "shillong", "agartala", "aizawl", "kohima", "panaji", "margao", "vasco", "puducherry",
    "kalyani", "nirsa", "kushinagar", "malerkotla", "sangrur", "budgam", "badgam",
}

PLACES = STATES | CITIES
