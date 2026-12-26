"""Account-scoped workbench appearance. Keeps review plans and estimates untouched."""
from hashlib import sha256
from typing import Literal
from tempfile import NamedTemporaryFile
from pathlib import Path
from pydantic import BaseModel,ConfigDict
import json,os
from .config import DATA

class Appearance(BaseModel):
    model_config=ConfigDict(extra='forbid')
    theme:Literal['blue','silver','ocean']='blue'
    density:Literal['regular','compact']='regular'
    reduced:bool=False

def location(who):
    key=sha256(json.dumps([who['tenant'],who['id']],ensure_ascii=False).encode()).hexdigest()
    return DATA/'appearance'/(key+'.json')

def register(app,principal):
    @app.get('/api/workbench/appearance')
    def load(who=principal):
        path=location(who)
        return Appearance.model_validate_json(path.read_bytes()) if path.is_file() else Appearance()

    @app.put('/api/workbench/appearance')
    def save(body:Appearance,who=principal):
        path=location(who)
        path.parent.mkdir(parents=True,exist_ok=True)
        with NamedTemporaryFile(dir=path.parent,delete=False) as out:
            out.write(body.model_dump_json().encode())
        try:
            os.replace(out.name,path)
        finally:
            Path(out.name).unlink(missing_ok=True)
        return body
