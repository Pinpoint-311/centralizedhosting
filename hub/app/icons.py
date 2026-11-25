"""Category icons for categories that come without one (a provider such as
SeeClickFix has no icons): the portal's own icon names, guessed from the
category's name the way the portal's icon picker suggests them
(frontend/src/components/categoryIcons.ts, suggestCategoryIcon). The table is
a copy of that file's keywords; a name the portal does not know renders as its
default icon, so a stale copy only costs a less specific icon."""
from __future__ import annotations

import re
from typing import List, Optional, Tuple

DEFAULT_ICON = "AlertCircle"

# (icon name, keywords, generic)
ICONS: List[Tuple[str, Tuple[str, ...], bool]] = [
    ('Construction', ('pothole', 'road repair', 'pavement', 'asphalt', 'road damage', 'street repair', 'paving',), False),
    ('TrafficCone', ('traffic', 'traffic safety', 'detour', 'work zone', 'speeding',), False),
    ('SignpostBig', ('street sign', 'road sign', 'sign', 'stop sign', 'signage',), False),
    ('Lightbulb', ('street lighting', 'street light', 'streetlight', 'lighting', 'light out', 'lamp',), False),
    ('Car', ('abandoned vehicle', 'abandoned car', 'vehicle', 'car',), False),
    ('CircleParking', ('parking', 'parking meter', 'permit parking',), False),
    ('Bus', ('bus', 'bus stop', 'transit', 'shuttle',), False),
    ('Bike', ('bike', 'bicycle', 'bike lane',), False),
    ('Footprints', ('sidewalk', 'crosswalk', 'pedestrian', 'curb',), False),
    ('Route', ('road', 'roadway', 'street', 'route',), False),
    ('Trash2', ('trash', 'garbage', 'refuse', 'litter', 'waste',), False),
    ('Recycle', ('recycling', 'recycle', 'compost',), False),
    ('Sofa', ('bulk', 'bulky', 'furniture', 'large item', 'appliance',), False),
    ('Sprout', ('brush', 'yard waste', 'branches', 'grass clippings',), False),
    ('Leaf', ('leaf', 'leaves',), False),
    ('Truck', ('missed pickup', 'missed collection', 'hauling', 'sanitation truck',), False),
    ('SprayCan', ('graffiti', 'vandalism', 'tagging',), False),
    ('Biohazard', ('hazardous', 'needle', 'syringe', 'biohazard', 'chemical',), False),
    ('Toilet', ('restroom', 'bathroom', 'toilet', 'porta potty',), False),
    ('Droplet', ('water', 'water main', 'leak', 'hydrant', 'water service',), False),
    ('Droplets', ('sewer', 'sanitary', 'septic', 'sewage', 'backup',), False),
    ('Waves', ('storm drain', 'catch basin', 'drainage', 'drain', 'culvert', 'stormwater',), False),
    ('CloudRain', ('flooding', 'flood', 'ponding', 'standing water',), False),
    ('Snowflake', ('snow', 'plow', 'plowing', 'ice', 'icy', 'salting', 'sanding',), False),
    ('Shovel', ('shovel', 'shoveling', 'unshoveled',), False),
    ('Wind', ('storm damage', 'wind', 'downed',), False),
    ('Thermometer', ('heat', 'cooling center', 'warming center', 'no heat',), False),
    ('Flame', ('burning', 'smoke', 'open burning', 'fire pit',), False),
    ('TreePine', ('park', 'parks', 'playground', 'open space',), False),
    ('Trees', ('tree', 'trees', 'tree trimming', 'tree removal', 'forestry', 'stump',), False),
    ('Axe', ('fallen tree', 'dead tree', 'limb',), False),
    ('Flower2', ('landscaping', 'garden', 'flower', 'mowing', 'overgrown',), False),
    ('FerrisWheel', ('recreation', 'amusement', 'carnival', 'event',), False),
    ('Volleyball', ('field', 'sports', 'court', 'athletic', 'ballfield',), False),
    ('Dumbbell', ('fitness', 'gym',), False),
    ('Tent', ('camping', 'campground', 'encampment',), False),
    ('Fence', ('fence', 'fencing', 'gate',), False),
    ('PawPrint', ('animal', 'animals', 'pet', 'pets', 'stray',), False),
    ('Dog', ('dog', 'dogs', 'barking', 'leash', 'dog waste',), False),
    ('Cat', ('cat', 'cats', 'feral',), False),
    ('Rat', ('rodent', 'rodents', 'rat', 'rats', 'mice',), False),
    ('Bug', ('insect', 'mosquito', 'bees', 'wasp', 'pest', 'pests',), False),
    ('Bird', ('bird', 'birds', 'geese',), False),
    ('Squirrel', ('wildlife', 'deer', 'raccoon', 'squirrel', 'dead animal',), False),
    ('Fish', ('fish', 'pond', 'lake',), False),
    ('Gavel', ('code enforcement', 'code violation', 'violation', 'ordinance', 'enforcement',), False),
    ('HardHat', ('construction permit', 'building permit', 'construction', 'contractor',), False),
    ('Stamp', ('permit', 'permits', 'approval', 'application', 'license application',), False),
    ('FileCheck', ('certificate of occupancy', 'certificate', 'certification', 'occupancy',), False),
    ('ClipboardCheck', ('inspection', 'inspections', 'inspector',), False),
    ('LandPlot', ('zoning', 'zoning permit', 'variance', 'land use', 'subdivision', 'site plan',), False),
    ('Ruler', ('survey', 'setback', 'property line',), False),
    ('Map', ('planning', 'master plan', 'map',), False),
    ('House', ('housing', 'property maintenance', 'residential', 'home',), False),
    ('Building2', ('building', 'commercial', 'business',), False),
    ('KeyRound', ('rental', 'landlord', 'tenant', 'rental registration',), False),
    ('DoorOpen', ('vacant', 'abandoned property', 'abandoned building', 'unsecured',), False),
    ('Volume2', ('noise', 'loud', 'music',), False),
    ('Hammer', ('repair', 'repairs',), False),
    ('Warehouse', ('facility', 'facilities', 'public works', 'garage',), False),
    ('Calculator', ('tax assessment', 'assessment', 'assessor', 'appraisal', 'reassessment',), False),
    ('Receipt', ('tax collection', 'tax bill', 'tax payment', 'property tax', 'taxes', 'tax',), False),
    ('DollarSign', ('fee', 'fees', 'payment', 'fine', 'fines',), False),
    ('Banknote', ('utility bill', 'billing', 'water bill', 'sewer bill',), False),
    ('Wallet', ('refund', 'refunds',), False),
    ('Briefcase', ('business license', 'license', 'licensing',), False),
    ('ScrollText', ('records', 'records request', 'opra', 'foia', 'public records',), False),
    ('FileText', ('form', 'forms', 'document', 'documents',), False),
    ('IdCard', ('registration', 'id card', 'dog license',), False),
    ('Vote', ('election', 'elections', 'voting', 'voter',), False),
    ('Accessibility', ('ada', 'accessibility', 'accessible', 'disability', 'wheelchair',), False),
    ('ShieldAlert', ('safety', 'hazard', 'unsafe', 'dangerous',), False),
    ('Siren', ('police', 'public safety', 'alarm',), False),
    ('Cctv', ('camera', 'cameras', 'surveillance',), False),
    ('Megaphone', ('complaint', 'complaints', 'notice', 'announcement',), False),
    ('Users', ('community', 'neighborhood', 'meeting', 'senior',), False),
    ('HeartHandshake', ('social services', 'assistance', 'welfare', 'food',), False),
    ('HandHelping', ('volunteer', 'volunteering', 'donation',), False),
    ('Library', ('library',), False),
    ('School', ('school', 'schools', 'crossing guard',), False),
    ('Landmark', ('town hall', 'municipal building', 'municipal', 'government', 'council',), False),
    ('Plug', ('power outage', 'outage', 'electric', 'electricity',), False),
    ('Zap', ('electrical', 'wires', 'power line', 'power lines',), False),
    ('RadioTower', ('cell tower', 'cable', 'internet', 'telecom',), False),
    ('Eye', ('observation', 'suspicious',), False),
    ('MessageCircleQuestion', ('question', 'questions', 'inquiry', 'general', 'other', 'info', 'information',), True),
    ('AlertCircle', ('concern', 'concerns', 'issue', 'problem',), True),
    ('Mailbox', ('mail', 'mailbox', 'postal',), False),
    ('Phone', ('phone', 'call',), False),
    ('Clock', ('hours', 'schedule',), False),
    ('Bell', ('alert', 'alerts', 'notification',), False),
    ('Wrench', ('maintenance', 'broken', 'fix',), False),
    ('Package', ('package', 'delivery',), False),
    ('Camera', ('photo',), False),
    ('Flag', ('flag',), False),
]


def _normalise(text: str) -> str:
    return " " + re.sub(r"[^a-z0-9]+", " ", text.lower()).strip() + " "


def suggest_icon(*texts: Optional[str]) -> str:
    """The best icon name for a category; longest matching phrase wins, generic
    words only when nothing specific matched. DEFAULT_ICON when none does."""
    text = _normalise(" ".join(t for t in texts if t))
    best: Optional[Tuple[str, float]] = None
    for name, keywords, generic in ICONS:
        for kw in keywords:
            k = _normalise(kw).strip()
            if not k or not re.search(" " + re.escape(k) + "s? ", text):
                continue
            score = (0.1 if generic else 1.0) * len(k)
            if best is None or score > best[1]:
                best = (name, score)
    return best[0] if best else DEFAULT_ICON
