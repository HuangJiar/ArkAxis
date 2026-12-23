import json,os
from pathlib import Path


ROOT=Path(__file__).resolve().parent
CONFIG=ROOT/'config'/'paths.json'
def read_config():
    try:
        data=json.loads(CONFIG.read_text(encoding='utf-8-sig'))
        if isinstance(data,dict):return {k:v for k,v in data.items() if isinstance(v,str)}
    except (OSError,ValueError):pass
    return {}

def resolve(value):
    value=value.strip().strip('"')
    return (ROOT/Path(os.path.expandvars(value)).expanduser()).resolve() if value else None

def resource(path):
    if not path:return None
    if path.name.lower()=='arknights-tile-pos':return path.parent
    return path if (path/'Arknights-Tile-Pos').is_dir() else path/'resource'

def gamedata(path):
    if not path:return None
    for sub in ('','zh_CN/gamedata','gamedata'):
        if (path/sub/'levels').is_dir():return path/sub
    return path

def lab_ready(path):
    return bool(path and (path/'battle.py').is_file() and (path/'.venv/Scripts/python.exe').is_file())

SETTINGS=read_config()
RESOURCE=resource(resolve(SETTINGS.get('maa',''))) or ROOT/'resource'
GAME=gamedata(resolve(SETTINGS.get('game_data','')))
LAB=resolve(os.environ.get('ARKLAB_ROOT',SETTINGS.get('arklab','')))
