from fastapi import FastAPI, UploadFile, File, HTTPException, Form
from pydantic import BaseModel
import shutil
import os
import json
import base64
import requests
from datetime import datetime
import fitz  # PyMuPDF
import glob

# 1. Configura tu API Key de Gemini
# Pega tu clave que empieza con AQ... aquí
API_KEY = "AQ.Ab8RN6I3eswU4vLJMj7QAQcMYn8LoUjpYOLzbhZkaxdN6nRA8A"

app = FastAPI(title="SOP-BD API", version="1.0")

UPLOAD_DIR = "uploads"
os.makedirs(os.path.join(UPLOAD_DIR, "audios"), exist_ok=True)
os.makedirs(os.path.join(UPLOAD_DIR, "docs"), exist_ok=True)

transcriptions_db = {}

class AiRequest(BaseModel):
    filename: str
    custom_instruction: str = None

def call_gemini(prompt: str, file_path: str = None) -> str:
    """Llama a Gemini usando la estructura HTTP exacta requerida por las claves AQ y la documentación curl."""

    # CORRECCIÓN: Nombre exacto del modelo según la documentación curl de Google
    url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-flash-latest:generateContent"

    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": API_KEY
    }

    parts = [{"text": prompt}]

    # Si hay un archivo (como un audio), lo convertimos a Base64 y lo adjuntamos
    if file_path and os.path.exists(file_path):
        with open(file_path, "rb") as f:
            file_data = f.read()
            b64_data = base64.b64encode(file_data).decode("utf-8")

        parts.append({
            "inline_data": {
                "mime_type": "audio/mp4",
                "data": b64_data
            }
        })

    payload = {
        "contents": [{
            "parts": parts
        }]
    }

    response = requests.post(url, headers=headers, data=json.dumps(payload))

    if response.status_code == 200:
        response_json = response.json()
        try:
            return response_json['candidates'][0]['content']['parts'][0]['text']
        except (KeyError, IndexError):
            raise Exception(f"Gemini no devolvió texto válido. Respuesta cruda: {response_json}")
    elif response.status_code == 503:
        raise Exception("Los servidores de Google están saturados en este momento (Error 503). Por favor, intenta de nuevo en unos minutos.")
    else:
        raise Exception(f"Error HTTP {response.status_code} de Gemini: {response.text}")

@app.get("/")
def home():
    return {"status": "Servidor SOP-BD Activo con Gemini AI (Headers)", "message": "Esperando archivos..."}

@app.post("/api/v1/upload/audio/")
async def upload_audio(file: UploadFile = File(...), folder: str = Form("General")):
    try:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_filename = file.filename.replace(" ", "_")
        if not safe_filename.endswith(".mp4"):
            safe_filename += ".mp4"

        file_location = f"{UPLOAD_DIR}/audios/{timestamp}_{safe_filename}"

        with open(file_location, "wb+") as file_object:
            shutil.copyfileobj(file.file, file_object)

        print(f"✅ ¡Nuevo audio recibido!: {safe_filename}")

        try:
            print("🎙️ Enviando audio a Gemini para transcripción...")
            prompt = "Por favor, escucha atentamente este audio y genera una transcripción exacta y detallada de lo que se dice."

            # Llamamos a nuestra función enviando el audio recién guardado
            transcription = call_gemini(prompt, file_location)

            original_request_name = file.filename.replace(" ", "_")
            transcriptions_db[original_request_name] = transcription

            print(f"📝 Transcripción completada: {transcription[:50]}...")

        except Exception as api_err:
            print(f"\n⚠️ Error en Gemini API: {api_err}")
            print("⚠️ Usando transcripción simulada (Fallback).")
            original_request_name = file.filename.replace(" ", "_")
            transcriptions_db[original_request_name] = f"[TRANSCRIPCIÓN PENDIENTE]\n\nHubo un error con Gemini al procesar tu audio: {api_err}\n\nPuedes usar el botón de Reintentar Transcripción más tarde."

        return {"info": "Audio guardado", "filename": safe_filename}

    except Exception as e:
        print(f"Error general: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/v1/upload/document/")
async def upload_document(file: UploadFile = File(...), folder: str = Form("General")):
    try:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_filename = file.filename.replace(" ", "_")
        file_location = f"{UPLOAD_DIR}/docs/{timestamp}_{safe_filename}"

        with open(file_location, "wb+") as file_object:
            shutil.copyfileobj(file.file, file_object)

        print(f"✅ ¡Nuevo documento recibido!: {safe_filename}")

        # Leemos el PDF localmente
        if safe_filename.lower().endswith(".pdf"):
            print("📄 Extrayendo texto del PDF...")
            try:
                doc = fitz.open(file_location)
                full_text = ""
                for page_num in range(min(5, len(doc))):
                    page = doc.load_page(page_num)
                    full_text += page.get_text() + "\n"

                if full_text.strip() == "":
                    full_text = "El PDF no tiene texto seleccionable."

                original_request_name = file.filename.replace(" ", "_")
                transcriptions_db[original_request_name] = full_text
                print(f"📚 PDF leído con éxito.")
            except Exception as pdf_err:
                print(f"⚠️ Error al leer PDF: {pdf_err}")

        return {"info": f"Documento guardado en '{file_location}'", "filename": safe_filename}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/v1/ai/force_transcript")
async def force_transcript(request: AiRequest):
    """Busca un archivo ya subido y fuerza la re-transcripción (Ideal si la cuota falló antes)"""
    safe_name = request.filename.replace(" ", "_")

    # 1. Buscar si es un audio
    audio_pattern = os.path.join(UPLOAD_DIR, "audios", f"*_{safe_name}*")
    audio_files = glob.glob(audio_pattern)

    if audio_files:
        file_location = audio_files[0]
        try:
            print("🔄 Forzando re-envío a Gemini...")
            prompt = "Escucha este audio y genera una transcripción detallada de lo que se dice."
            transcription = call_gemini(prompt, file_location)

            transcriptions_db[safe_name] = transcription
            print(f"✅ ¡Fuerza Bruta Exitosa! Archivo {safe_name} transcrito.")
            return {"result": "✅ Transcripción forzada generada con éxito."}
        except Exception as e:
             return {"result": f"❌ Falló nuevamente al forzar: {e}"}

    # 2. Si no era un audio, tal vez es un documento.
    doc_pattern = os.path.join(UPLOAD_DIR, "docs", f"*_{safe_name}*")
    doc_files = glob.glob(doc_pattern)

    if doc_files:
        file_location = doc_files[0]
        if safe_name.lower().endswith(".pdf"):
            try:
                doc = fitz.open(file_location)
                full_text = ""
                for page_num in range(min(5, len(doc))):
                    page = doc.load_page(page_num)
                    full_text += page.get_text() + "\n"

                transcriptions_db[safe_name] = full_text
                return {"result": "✅ Documento re-leído con éxito."}
            except Exception as e:
                return {"result": f"❌ Error leyendo PDF local: {e}"}

    return {"result": f"❌ No se encontró el archivo físico de {safe_name} en el servidor para reintentar."}

@app.post("/api/v1/ai/transcript")
async def generate_transcript(request: AiRequest):
    safe_name = request.filename.replace(" ", "_")
    transcript = transcriptions_db.get(safe_name)
    if not transcript:
        return {"result": f"No se encontró transcripción para {safe_name}. Asegúrate de que el audio se subió correctamente."}

    if safe_name.lower().endswith(".pdf"):
         return {"result": f"--- TEXTO EXTRAÍDO DEL DOCUMENTO ---\n\n{transcript[:1500]}..."}

    return {"result": transcript}

@app.post("/api/v1/ai/summary")
async def generate_summary(request: AiRequest):
    safe_name = request.filename.replace(" ", "_")
    transcript = transcriptions_db.get(safe_name)
    if not transcript:
        return {"result": f"❌ Sube el archivo primero para poder resumirlo."}

    try:
        print("🧠 Generando resumen REAL con Gemini...")
        
        # Incorporar la instrucción personalizada si el usuario la mandó
        instruction_text = f"\nInstrucción especial del usuario: {request.custom_instruction}\n" if request.custom_instruction else ""
        
        prompt = f"Eres un asistente de estudio experto. Resume este texto de una clase. Destaca los conceptos clave en viñetas.{instruction_text}\n\nTexto original:\n{transcript[:5000]}"
        result = call_gemini(prompt)

        prefix = "📄 RESUMEN DEL DOCUMENTO" if safe_name.lower().endswith(".pdf") else "🎙️ RESUMEN DE LA CLASE"
        return {"result": f"{prefix}:\n\n{result}"}
    except Exception as e:
        return {"result": f"⚠️ Error generando resumen con Gemini: {e}"}

@app.post("/api/v1/ai/quiz")
async def generate_quiz(request: AiRequest):
    safe_name = request.filename.replace(" ", "_")
    transcript = transcriptions_db.get(safe_name)
    if not transcript:
         return {"result": f"❌ Sube el archivo primero para evaluarlo."}

    try:
        print("🧠 Generando Quiz REAL con Gemini...")
        instruction_text = f"\nEl usuario solicitó esto específicamente: {request.custom_instruction}\n" if request.custom_instruction else ""
        
        # Exigimos JSON puro al modelo
        prompt = f"""Eres un profesor universitario. Basado estrictamente en el siguiente texto, genera un quiz real de 3 preguntas de opción múltiple.{instruction_text}
DEVUELVE EL RESULTADO ESTRICTAMENTE COMO UN ARRAY JSON VÁLIDO. No añadas Markdown ni texto extra. Formato esperado:
[
  {{
    "pregunta": "Pregunta 1",
    "opciones": ["a) Opción 1", "b) Opción 2", "c) Opción 3"],
    "correcta": 1
  }}
]

Texto de la clase:
{transcript[:5000]}"""
        
        result = call_gemini(prompt)
        return {"result": result}
    except Exception as e:
        return {"result": f"⚠️ Error generando quiz con Gemini: {e}"}
