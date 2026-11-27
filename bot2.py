import asyncio
from datetime import datetime, timedelta
import json
import os
import re

from aiohttp import web
import discord
from discord.ext import commands, tasks
import pytz

TOKEN = os.getenv(
    "DISCORD_TOKEN",
)
WHITELIST_FILE = "servidores_autorizados.json"
SERVIDORES_GRATUITOS = {1575380591581331526, 1568688485370429481}
NGROK_URL = "https://ducking-radiant-twirl.ngrok-free.dev"

SERVIDOR_PRINCIPAL_ID = 1575380591581331526
SERVIDOR_CROWN_LEAGUE_ID = 1568688485370429481

ADMIN_POR_SERVIDOR = {
    SERVIDOR_PRINCIPAL_ID: 381904223450824704,
    SERVIDOR_CROWN_LEAGUE_ID: 1109497115362738348,
}

STREAMERS_TORNEO_IDS = [
    381904223450824704,
]

CANAL_ALERTAS = "dias-de-partidas"
CANAL_RESULTADOS = "resultados"
CANAL_BIENVENIDAS = "bienvenidas"
CANAL_STREAMS = "directos-del-torneo"

ARCHIVO_PARTIDOS = "partidos_torneo.json"

TZ_NICARAGUA = pytz.timezone("America/Managua")
ZONAS_HORARIAS = {
    "🇳🇮 Nicaragua": pytz.timezone("America/Managua"),
    "🇲🇽 México (Noroeste / Tijuana)": pytz.timezone("America/Tijuana"),
    "🇲🇽 México (Pacífico / Hermosillo)": pytz.timezone("America/Hermosillo"),
    "🇲🇽 México (Centro / CDMX)": pytz.timezone("America/Mexico_City"),
    "🇲🇽 México (Sureste / Cancún)": pytz.timezone("America/Cancun"),
    "🇨🇱 Chile": pytz.timezone("America/Santiago"),
    "🇦🇷 Argentina": pytz.timezone("America/Argentina/Buenos_Aires"),
}

intents = discord.Intents.default()
intents.message_content = True
intents.members = True
intents.guilds = True
intents.presences = True

bot = commands.Bot(command_prefix="!", intents=intents)
streams_activos = set()


class WebhookServer:

  def __init__(self, bot_instance, host: str = "0.0.0.0", port: int = 8080):
    self.bot = bot_instance
    self.host = host
    self.port = port
    self.app = web.Application()
    self.app.router.add_post("/webhooks/paypal", self.handle_paypal)
    self.runner = None

  async def start(self) -> None:
    self.runner = web.AppRunner(self.app)
    await self.runner.setup()
    site = web.TCPSite(self.runner, self.host, self.port)
    await site.start()
    print(f"Webhook Server ready and listening at: {NGROK_URL}")

  async def handle_paypal(self, request: web.Request) -> web.Response:
    try:
      payload = await request.json()
    except Exception:
      return web.Response(status=400, text="Invalid JSON")

    event_type = payload.get("event_type")
    resource = payload.get("resource", {})
    guild_id_raw = resource.get("custom_id")

    if (
        event_type in ("PAYMENT.SALE.COMPLETED", "BILLING.SUBSCRIPTION.ACTIVATED")
        and guild_id_raw
    ):
      try:
        guild_id = int(guild_id_raw)
        print(f"Authorized guild {guild_id} via PayPal.")
      except ValueError:
        pass
    elif (
        event_type
        in ("BILLING.SUBSCRIPTION.CANCELLED", "BILLING.SUBSCRIPTION.EXPIRED")
        and guild_id_raw
    ):
      try:
        guild_id = int(guild_id_raw)
        print(f"Revoked guild {guild_id} via PayPal.")
      except ValueError:
        pass

    return web.Response(status=200, text="OK")


def cargar_partidos():
  if os.path.exists(ARCHIVO_PARTIDOS):
    try:
      with open(ARCHIVO_PARTIDOS, "r", encoding="utf-8") as f:
        return json.load(f)
    except json.JSONDecodeError:
      return []
  return []


def guardar_partidos(partidos):
  with open(ARCHIVO_PARTIDOS, "w", encoding="utf-8") as f:
    json.dump(partidos, f, indent=4, ensure_ascii=False)


partidos_programados = cargar_partidos()


def extraer_fecha_hora(texto):
  patron_fecha = r"(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2,4}))?"
  patron_hora = r"(\d{1,2}):(\d{2})\s*(am|pm|AM|PM)?"

  match_fecha = re.search(patron_fecha, texto)
  match_hora = re.search(patron_hora, texto)

  if not match_fecha or not match_hora:
    return None

  ahora_ni = datetime.now(TZ_NICARAGUA)
  dia = int(match_fecha.group(1))
  mes = int(match_fecha.group(2))
  anio = int(match_fecha.group(3)) if match_fecha.group(3) else ahora_ni.year
  if anio < 100:
    anio += 2000

  hora = int(match_hora.group(1))
  minuto = int(match_hora.group(2))
  ampm = match_hora.group(3)

  if ampm:
    ampm = ampm.lower()
    if ampm == "pm" and hora < 12:
      hora += 12
    elif ampm == "am" and hora == 12:
      hora = 0

  try:
    dt_naive = datetime(anio, mes, dia, hora, minuto)
    dt_ni = TZ_NICARAGUA.localize(dt_naive)
    return dt_ni
  except ValueError:
    return None


def formatear_horarios(dt_ni):
  lineas = []
  for nombre, tz in ZONAS_HORARIAS.items():
    dt_local = dt_ni.astimezone(tz)
    lineas.append(f"**{nombre}:** {dt_local.strftime('%I:%M %p (%H:%M)')}")
  return "\n".join(lineas)


@bot.event
async def on_ready():
  print(f"Bot conectado como {bot.user} (ID: {bot.user.id})")
  if not verificar_recordatorios.is_running():
    verificar_recordatorios.start()


@bot.event
async def on_member_join(member):
  canal = discord.utils.get(member.guild.text_channels, name=CANAL_BIENVENIDAS)
  if canal:
    embed = discord.Embed(
        title=(
            "¡Bienvenido al Servidor del Torneo, gracias por unirte y esperamos"
            " seguir contando contigo!"
        ),
        description=(
            f"Hola {member.mention}, bienvenido líder.\n\n"
            "Por favor revisa los canales de reglas, anuncios y horarios de"
            " versus. Si necesitas coordinar un encuentro, mantente atento a los"
            " avisos del staff."
        ),
        color=discord.Color.purple(),
    )
    await canal.send(content=member.mention, embed=embed)


@bot.event
async def on_presence_update(before, after):
  if after.guild.id != SERVIDOR_PRINCIPAL_ID:
    return
  if after.id not in STREAMERS_TORNEO_IDS:
    return

  actividad_stream_antes = next(
      (act for act in before.activities if isinstance(act, discord.Streaming)),
      None,
  )
  actividad_stream_ahora = next(
      (act for act in after.activities if isinstance(act, discord.Streaming)),
      None,
  )

  if not actividad_stream_antes and actividad_stream_ahora:
    if after.id in streams_activos:
      return
    streams_activos.add(after.id)

    canal_streams = discord.utils.get(
        after.guild.text_channels, name=CANAL_STREAMS
    )
    if canal_streams:
      embed_stream = discord.Embed(
          title=f"🔴 ¡{after.display_name} está en vivo!",
          description=actividad_stream_ahora.name
          or "Transmisión del torneo en curso",
          url=actividad_stream_ahora.url,
          color=discord.Color.from_rgb(145, 70, 255),
          timestamp=datetime.now(TZ_NICARAGUA),
      )
      if actividad_stream_ahora.game:
        embed_stream.add_field(
            name="Juego / Categoría",
            value=actividad_stream_ahora.game,
            inline=True,
        )
      if actividad_stream_ahora.platform:
        embed_stream.add_field(
            name="Plataforma",
            value=actividad_stream_ahora.platform,
            inline=True,
        )
      embed_stream.add_field(
          name="Enlace directo",
          value=f"[Ver transmisión aquí]({actividad_stream_ahora.url})",
          inline=False,
      )
      embed_stream.set_thumbnail(url=after.display_avatar.url)

      await canal_streams.send(
          content=(
              f"@everyone 🎥 ¡**{after.mention}** ha iniciado directo del"
              " torneo!"
          ),
          embed=embed_stream,
          allowed_mentions=discord.AllowedMentions(everyone=True),
      )

  elif actividad_stream_antes and not actividad_stream_ahora:
    streams_activos.discard(after.id)


@bot.event
async def on_message(message):
  if message.author.bot or not message.guild:
    return

  contenido_lower = message.content.lower()
  nombre_canal = message.channel.name.lower()

  # 1. Detección de resultados en canales llamados 'resultados'
  if nombre_canal == CANAL_RESULTADOS.lower():
    palabras_resultado = [
        "vs",
        "ganó",
        "gano",
        "ganador",
        "resultado",
        "marcador",
        "2-0",
        "2-1",
        "1-2",
        "0-2",
        "3-0",
        "3-1",
        "3-2",
    ]
    if (
        any(palabra in contenido_lower for palabra in palabras_resultado)
        or message.attachments
    ):
      embed_resultado = discord.Embed(
          title="📊 Resultado del Torneo Reportado",
          description=(
              f"**Reportado por:** {message.author.mention}\n**Canal"
              f" original:** {message.channel.mention}"
          ),
          color=discord.Color.gold(),
          timestamp=datetime.now(TZ_NICARAGUA),
      )
      embed_resultado.add_field(
          name="Contenido",
          value=message.content or "*[Solo imagen/adjunto]*",
          inline=False,
      )
      embed_resultado.add_field(
          name="Enlace directo",
          value=f"[Ir al mensaje]({message.jump_url})",
          inline=False,
      )
      if message.attachments:
        embed_resultado.set_image(url=message.attachments[0].url)

      try:
        await message.channel.send(embed=embed_resultado)
      except discord.Forbidden:
        print(
            "No se pudo enviar el reporte al canal"
            f" {message.channel.name}. Revisa los permisos del bot."
        )

  # 2. Detección de anuncios/programación de partidos en TODO el servidor
  palabras_torneo = [
      "torneo",
      "contra",
      "versus",
      "vs",
      "partido",
      "encuentro",
      "ronda",
      "cuartos",
      "semifinal",
      "final",
      "grupo",
  ]
  if any(p in contenido_lower for p in palabras_torneo):
    dt_partido = extraer_fecha_hora(message.content)
    if dt_partido and dt_partido > datetime.now(TZ_NICARAGUA):
      nuevo_partido = {
          "id": f"{message.guild.id}_{message.id}",
          "guild_id": message.guild.id,
          "canal_origen": message.channel.name,
          "mensaje_url": message.jump_url,
          "descripcion": message.content[:300],
          "timestamp": dt_partido.timestamp(),
          "fecha_texto": dt_partido.strftime("%d/%m/%Y %I:%M %p"),
          "notificado": False,
      }
      partidos_programados.append(nuevo_partido)
      guardar_partidos(partidos_programados)

      embed_confirm = discord.Embed(
          title="📅 Encuentro Registrado",
          description="Se ha detectado y guardado la programación del partido.",
          color=discord.Color.green(),
      )
      embed_confirm.add_field(
          name="Fecha (Hora Nicaragua)",
          value=nuevo_partido["fecha_texto"],
          inline=False,
      )
      embed_confirm.add_field(
          name="Horarios Internacionales",
          value=formatear_horarios(dt_partido),
          inline=False,
      )
      try:
        await message.channel.send(embed=embed_confirm)
      except discord.Forbidden:
        print(f"Sin permiso para responder en #{message.channel.name}.")

  await bot.process_commands(message)


@tasks.loop(seconds=30)
async def verificar_recordatorios():
  ahora = datetime.now(TZ_NICARAGUA)
  cambios = False

  for partido in partidos_programados:
    if partido.get("notificado"):
      continue

    dt_partido = datetime.fromtimestamp(partido["timestamp"], TZ_NICARAGUA)
    diferencia = dt_partido - ahora

    if timedelta(minutes=-5) <= diferencia <= timedelta(minutes=30):
      guild = bot.get_guild(partido["guild_id"])
      if guild:
        nombres_canales = [CANAL_ALERTAS, "fechas"]
        for nombre_c in nombres_canales:
          canal_destino = discord.utils.get(
              guild.text_channels, name=nombre_c
          )
          if canal_destino:
            embed_alerta = discord.Embed(
                title="⏰ ¡RECORDATORIO DE VERSUS EN 30 MINUTOS!",
                description=(
                    f"**Detalle:**\n{partido['descripcion']}\n\n[Ver anuncio"
                    f" original]({partido['mensaje_url']})"
                ),
                color=discord.Color.red(),
            )
            embed_alerta.add_field(
                name="🌍 Horarios por País",
                value=formatear_horarios(dt_partido),
                inline=False,
            )
            try:
              await canal_destino.send(
                  content=(
                      "@everyone 🚨 ¡Atención líderes! Se acerca el encuentro:"
                  ),
                  embed=embed_alerta,
                  allowed_mentions=discord.AllowedMentions(everyone=True),
              )
            except discord.Forbidden:
              print(
                  f"No se pudo enviar el recordatorio al canal {nombre_c}."
              )

      partido["notificado"] = True
      cambios = True

  if cambios:
    guardar_partidos(partidos_programados)


@bot.command(name="partidos")
async def listar_partidos(ctx):
  ahora_ts = datetime.now(TZ_NICARAGUA).timestamp()
  pendientes = [
      p
      for p in partidos_programados
      if p["guild_id"] == ctx.guild.id and p["timestamp"] > (ahora_ts - 3600)
  ]
  pendientes.sort(key=lambda x: x["timestamp"])

  if not pendientes:
    await ctx.send(
        "📭 No hay partidos programados próximamente en este servidor."
    )
    return

  embed = discord.Embed(
      title="📋 Próximos Partidos Programados", color=discord.Color.blue()
  )
  for i, p in enumerate(pendientes[:10], start=1):
    estado = "✅ Alerta enviada" if p["notificado"] else "⏳ Pendiente"
    embed.add_field(
        name=f"{i}. {p['fecha_texto']} (NI) — {estado}",
        value=(
            f"{p['descripcion'][:120]}...\n[Ir al mensaje]({p['mensaje_url']})"
        ),
        inline=False,
    )

  await ctx.send(embed=embed)


@bot.command()
async def torneo(ctx):
  await ctx.send("Panel del torneo activo.")


async def main():
  webhook_srv = WebhookServer(bot, port=8080)
  await webhook_srv.start()
  await bot.start(TOKEN)


if __name__ == "__main__":
  asyncio.run(main())
