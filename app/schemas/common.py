from pydantic import BaseModel

class GenericMessage(BaseModel):
    message: str
    
class GenericResponse(BaseModel):
    status: str
    message: str