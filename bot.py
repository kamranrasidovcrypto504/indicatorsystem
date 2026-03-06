import ccxt
import pandas as pd
import ta # pandas-ta yerine bunu kullanıyoruz (Sorunsuz kütüphane)
import requests
import time
import threading
from flask import Flask
import os

# --- AYARLAR ---
# Token'ları kodun içine yazmıyoruz, Render üzerinden çekeceğiz!
TELEGRAM_BOT_TOKEN = os.environ.get('TELEGRAM_BOT_TOKEN')
TELEGRAM_CHAT_ID = os.environ.get('TELEGRAM_CHAT_ID')

# Binance Futures (USDT-M) bağlantısı
exchange = ccxt.binance({
    'enableRateLimit': True,
    'options': {
        'defaultType': 'future'
    }
})

# --- TELEGRAM MESAJ FONKSİYONU ---
def send_telegram_message(message):
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message,
        "parse_mode": "HTML"
    }
    try:
        requests.post(url, json=payload)
    except Exception as e:
        print(f"Telegram hatası: {e}")

# --- HEIKIN ASHI HESAPLAMA FONKSİYONU ---
def calculate_heikin_ashi(df):
    ha_df = df.copy()
    ha_df['HA_Close'] = (df['open'] + df['high'] + df['low'] + df['close']) / 4
    ha_open = [(df['open'].iloc[0] + df['close'].iloc[0]) / 2]
    for i in range(1, len(df)):
        ha_open.append((ha_open[i-1] + ha_df['HA_Close'].iloc[i-1]) / 2)
    ha_df['HA_Open'] = ha_open
    ha_df['HA_High'] = ha_df[['high', 'HA_Open', 'HA_Close']].max(axis=1)
    ha_df['HA_Low'] = ha_df[['low', 'HA_Open', 'HA_Close']].min(axis=1)
    return ha_df

# --- VERİ ÇEKME FONKSİYONU ---
def fetch_ohlcv(symbol, timeframe, limit=200):
    try:
        bars = exchange.fetch_ohlcv(symbol, timeframe, limit=limit)
        df = pd.DataFrame(bars, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
        df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
        return df
    except Exception as e:
        print(f"Veri çekme hatası ({symbol} - {timeframe}): {e}")
        return None

# --- MARKET ANALİZİ ---
def analyze_markets():
    print("Market analizi başlıyor (Heikin Ashi Modeli)...")
    try:
        markets = exchange.load_markets()
        
        # SADECE USDT.P (Sürekli Vadeli / Perpetual) coinleri filtreler
        symbols = [
            s for s in markets.keys() 
            if markets[s].get('active') == True 
            and markets[s].get('type') == 'swap'  # Sadece Sürekli Vadeli (Perpetual)
            and markets[s].get('quote') == 'USDT' # Sadece USDT pariteleri
        ]
        
        for symbol in symbols:
            time.sleep(0.5)
            
            # --- 1. ADIM: 30 Dakikalık Grafik ---
            df_30m = fetch_ohlcv(symbol, '30m')
            if df_30m is None or len(df_30m) < 50:
                continue

            ha_30m = calculate_heikin_ashi(df_30m)

            # YENİ KÜTÜPHANE İLE MFI (14) HESAPLAMASI
            ha_30m['MFI'] = ta.volume.money_flow_index(
                high=ha_30m['HA_High'], 
                low=ha_30m['HA_Low'], 
                close=ha_30m['HA_Close'], 
                volume=ha_30m['volume'], 
                window=14
            )
            
            # YENİ KÜTÜPHANE İLE EMA (9) HESAPLAMASI (MFI Üzerinden)
            ha_30m['EMA_MFI'] = ta.trend.ema_indicator(close=ha_30m['MFI'], window=9)

            prev = ha_30m.iloc[-2]
            curr = ha_30m.iloc[-1]

            if pd.isna(curr['MFI']) or pd.isna(curr['EMA_MFI']):
                continue

            signal_type = None

            # OVERSOLD (<=20) YUKARI KESİŞİM (LONG)
            if prev['MFI'] < prev['EMA_MFI'] and curr['MFI'] > curr['EMA_MFI'] and curr['MFI'] <= 20:
                signal_type = "LONG"
            
            # OVERBOUGHT (>=80) AŞAĞI KESİŞİM (SHORT)
            elif prev['MFI'] > prev['EMA_MFI'] and curr['MFI'] < curr['EMA_MFI'] and curr['MFI'] >= 80:
                signal_type = "SHORT"

            if not signal_type:
                continue

            # --- 2. ADIM: 15 Dakikalık RSI Teyidi ---
            df_15m = fetch_ohlcv(symbol, '15m')
            if df_15m is None or len(df_15m) < 50:
                continue
            
            ha_15m = calculate_heikin_ashi(df_15m)
            
            # YENİ KÜTÜPHANE İLE RSI (14) HESAPLAMASI
            ha_15m['RSI'] = ta.momentum.rsi(close=ha_15m['HA_Close'], window=14)
            current_rsi_15m = ha_15m.iloc[-1]['RSI']
            
            confirmation = False
            
            if signal_type == "LONG" and current_rsi_15m < 30:
                confirmation = True
            elif signal_type == "SHORT" and current_rsi_15m > 70:
                confirmation = True

            # --- 3. ADIM: TELEGRAM ---
            if confirmation:
                formatted_symbol = symbol.replace(':USDT', 'USDT')
                emoji = "🟢" if signal_type == "LONG" else "🔴"
                
                msg = (
                    f"🚨 <b>MFI + EMA SİNYALİ ONAYLANDI!</b> 🚨\n\n"
                    f"💎 <b>Coin:</b> #{formatted_symbol}\n"
                    f"{emoji} <b>Yön:</b> {signal_type}\n"
                    f"🕯 <b>Mum Tipi:</b> Heikin Ashi\n\n"
                    f"📊 <b>30m Analiz:</b>\n"
                    f"MFI Değeri: {curr['MFI']:.2f}\n"
                    f"EMA Değeri: {curr['EMA_MFI']:.2f}\n"
                    f"<i>(Kesişim Gerçekleşti)</i>\n\n"
                    f"🔥 <b>15m RSI (Heatmap):</b> {current_rsi_15m:.2f}\n"
                    f"⏳ <b>Zaman:</b> {pd.Timestamp.utcnow().strftime('%Y-%m-%d %H:%M:%S')} UTC"
                )
                send_telegram_message(msg)
                print(f"Sinyal Gönderildi: {symbol} - {signal_type}")

    except Exception as e:
        print(f"Döngü hatası: {e}")

# --- BOT DÖNGÜSÜ ---
def run_bot():
    # Başlangıç mesajını Telegram'a gönder
    start_msg = (
        "🤖 <b>Sistem Başarıyla Başlatıldı!</b>\n\n"
        "⚡️ <i>Strateji:</i> Heikin Ashi (MFI + EMA)\n"
        "🔍 <i>Durum:</i> 7/24 Piyasa Taraması Aktif.\n"
        "⏳ Sinyaller aranıyor..."
    )
    send_telegram_message(start_msg)
    
    # Terminale de bilgi yazdır
    print("Bot başlatıldı. Heikin Ashi mumlarında MFI sinyalleri aranıyor...")
    
    # Sonsuz döngüye gir ve analize başla
    while True:
        analyze_markets()
        time.sleep(180)

# --- FLASK WEB SERVER ---
app = Flask(__name__)

@app.route('/')
def keep_alive():
    return "Heikin Ashi MFI Trading Bot Aktif ve Calisiyor!"

if __name__ == '__main__':
    bot_thread = threading.Thread(target=run_bot)
    bot_thread.daemon = True
    bot_thread.start()
    port = int(os.environ.get('PORT', 10000))

    app.run(host='0.0.0.0', port=port)
