//+------------------------------------------------------------------+
//|            ALQASEMY_TRADER_EA_v15.5.mq5                          |
//|   Institutional Position Lifecycle + Adaptive Protection         |
//|   Backend-Compatible Edition (V2 API)                            |
//|                                                                  |
//|   Changelog v15.4 → v15.5:                                       |
//|   - Poll() sends account_number in /commands URL                 |
//|   - SyncPositions() sends identifier, magic, current_price,      |
//|     open_time                                                    |
//|   - specs/sync sends freeze_level_points                         |
//|   - candles/sync sends is_closed                                 |
//|   - Report() sends mt5_retcode                                   |
//|   - New: PollPositionCommands() for smart position management    |
//|   - New: ExecutePositionCommand() handles MODIFY_SL_TP,          |
//|     CLOSE_POSITION, PARTIAL_CLOSE, MOVE_TO_BREAKEVEN,            |
//|     TRAILING_STOP                                                |
//|   - New: ReportPositionCommand() reports to /position-commands   |
//|   - Added IANA broker timezone support for candle/spec sync       |
//|   - Verifies the latest closed candle persisted before success    |
//|   - Sends swap mode, triple-rollover day and margin estimate      |
//|   - Aligns terminal risk limits and UTC daily reset with backend  |
//|   - Normalizes spread and deviation limits in pips across digits |
//+------------------------------------------------------------------+
#property strict
#property version "15.50"

#include <Trade/Trade.mqh>

//====================================================================
// ENUMS
//====================================================================
enum ENUM_POSITION_SCOPE
{
   EA_POSITIONS_ONLY     = 0,
   ALL_ACCOUNT_POSITIONS = 1
};

enum ENUM_SYNC_STEP
{
   SYNC_IDLE = 0,
   SYNC_HEARTBEAT,
   SYNC_POSITIONS,
   SYNC_PENDING,
   SYNC_SYMBOL_EUR,
   SYNC_SYMBOL_XAU,
   SYNC_SYMBOL_GBP,
   SYNC_HISTORY,
   SYNC_WRAP
};

//====================================================================
// INPUTS — BACKEND
//====================================================================
input group "=== BACKEND CONNECTION ==="
input string BackendURL              = "https://alqasemy-trader.onrender.com";
input string EAToken                 = "SET_MT5_API_KEY_IN_EA_INPUT";
input string EAId                    = "MT5-ALQASEMY-01";
input int    PollSeconds             = 10;
input int    SyncIntervalSeconds     = 10;
input int    PositionMgmtPollSeconds = 5;
input int    QuoteSyncSeconds         = 8;   // Keep quote age below the backend's 15s freshness gate
input int    HistorySyncSeconds       = 900; // Trade history is not a high-frequency feed
input int    HttpTimeoutMs           = 5000;
input bool   BackendSendsUTC         = true;
input string BrokerServerTimeZone    = ""; // Required IANA zone, e.g. Europe/London.
input bool   WarnIfSyncScopeWide     = true;
input bool   ReportTPExtensions      = false;
input bool   EnablePositionMgmtPoll  = true;   // ✅ جديد: تفعيل polling أوامر الإدارة

//====================================================================
// INPUTS — SYMBOLS
//====================================================================
input group "=== TRADING SYMBOLS ==="
input string SymbolXAU               = "XAUUSD";
input string SymbolEUR               = "EURUSD";
input string SymbolGBP               = "GBPUSD";
input bool   EnableEURUSDTrading      = true;
input bool   EnableGBPUSDTrading      = true;
input bool   EnableXAUUSDTrading      = false; // Optional legacy market; never blocks EURUSD/GBPUSD.
input ENUM_TIMEFRAMES DirectionTimeframe      = PERIOD_H1;
input ENUM_TIMEFRAMES ConfirmationTimeframe   = PERIOD_M15;
input ENUM_TIMEFRAMES EntryTimeframe          = PERIOD_M5;

input group "=== CANDLE SYNC ==="
input int DirectionCandlesInitial    = 200;
input int ConfirmationCandlesInitial = 300;
input int EntryCandlesInitial        = 500;
input int CandleRecoveryBatch        = 500;
input int CandleRecoveryRoundsPerSync= 10;

//====================================================================
// INPUTS — EXECUTION
//====================================================================
input group "=== EXECUTION ==="
input long Magic                     = 2026082801;
input bool AllowTrading              = false; // Explicit opt-in only after broker profile and Demo validation.
input double MaxDeviationPips       = 2.0;
input int  MinCommandAgeSeconds      = 0;
input int  MaxCommandAgeSeconds      = 3600;
input int  MutexTTLSeconds           = 45;
input int  TradeCooldownSeconds      = 300;

//====================================================================
// INPUTS — RISK
//====================================================================
input group "=== RISK ENGINE ==="
// Keep terminal-side guards at least as strict as the backend risk defaults.
input double MaxRiskPerTradePct      = 0.50;
input int    MaxOpenPositionsTotal   = 1;
input int    MaxOpenPositionsPerSymbol = 1;
input int    MaxPendingOrdersTotal   = 1;
input int    MaxPendingOrdersPerSymbol = 1;
input double MaxSymbolExposureLots   = 1.00;
input double MaxDailyLossPct         = 3.00;
input double MaxDrawdownPct          = 10.00;
input double MinMarginLevelPct       = 300.0;
input double MaxSpreadPips          = 3.5;
input double MaxGoldVolume           = 0.05;
input bool   UseManualRiskFallback   = false; // Fail closed if broker profit calculation is unavailable.

//====================================================================
// INPUTS — LOGGING
//====================================================================
input group "=== LOGGING / DIAGNOSTICS ==="
input bool VerboseLogging            = true;
input bool ShowDiagnosticsPanel      = true;
input int  DiagnosticsUpdateMs       = 1000;

//====================================================================
// INPUTS — SMART MANAGER
//====================================================================
input group "=== SMART MANAGER (GENERAL) ==="
input bool                EnableSmartPositionManager = true;
input ENUM_POSITION_SCOPE ManagementScope            = EA_POSITIONS_ONLY;
input ENUM_POSITION_SCOPE SyncScope                  = ALL_ACCOUNT_POSITIONS;
input bool                EnableBreakEven            = true;
input bool                EnableProfitLock           = true;
input bool                EnableDynamicTrailing      = true;
input bool                EnableTPProtection         = true;
input bool                EnableGivebackClose        = true;
input bool                EnableEarlyReversalClose   = false;
input bool                EnableProtectionLogging    = true;
input int                 ManagementIntervalSeconds  = 1;
input int                 ManagementThrottleMs       = 200;
input int                 ModificationCooldownSeconds= 5;
input int                 CloseRetryCooldownSeconds  = 15;
input ENUM_TIMEFRAMES     ATRTimeframe               = PERIOD_M15;
input int                 MinStopDistanceBuffer      = 2;

//====================================================================
// INPUTS — TRAILING TP GENERAL
//====================================================================
input group "=== TRAILING TP (GENERAL) ==="
input bool   EnableTrailingTP              = true;
input int    TrailingTP_CooldownSeconds    = 15;
input double TrailingTP_MinDeltaATR        = 0.5;
input int    TrailingTP_TrendADXMin        = 20;
input bool   TrailingTP_RequireTrend       = true;
input int    TrailingTP_TrendEMAPeriod     = 50;

//====================================================================
// INPUTS — XAUUSD PROTECTION
//====================================================================
input group "=== XAUUSD PROTECTION ==="
input double XAU_BreakEvenR          = 0.80;
input double XAU_ProfitLockR         = 1.20;
input double XAU_MinProfitLockR      = 0.30;
input double XAU_TrailingStartR      = 1.50;
input double XAU_ATRMultiplier       = 2.00;
input int    XAU_ATRPeriod           = 14;
input double XAU_TPProtectionPct     = 70.0;
input double XAU_GivebackActivationR = 1.00;
input double XAU_MaxGivebackR        = 0.60;
input double XAU_ReversalActivationR = 0.80;
input int    XAU_ReversalRSIPeriod   = 14;
input int    XAU_ReversalEMAPeriod   = 20;
input int    XAU_ReversalMinScore    = 3;

input group "=== XAUUSD TRAILING TP ==="
input bool   XAU_EnableTrailingTP         = true;
input double XAU_TrailingTP_StartR        = 1.0;
input double XAU_TrailingTP_DistanceATR   = 2.0;
input double XAU_TrailingTP_ProximityATR  = 0.3;
input int    XAU_TrailingTP_MaxExtensions = 20;

//====================================================================
// INPUTS — EURUSD PROTECTION
//====================================================================
input group "=== EURUSD PROTECTION ==="
input double EUR_BreakEvenR          = 0.70;
input double EUR_ProfitLockR         = 1.00;
input double EUR_MinProfitLockR      = 0.25;
input double EUR_TrailingStartR      = 1.30;
input double EUR_ATRMultiplier       = 1.50;
input int    EUR_ATRPeriod           = 14;
input double EUR_TPProtectionPct     = 75.0;
input double EUR_GivebackActivationR = 0.80;
input double EUR_MaxGivebackR        = 0.50;
input double EUR_ReversalActivationR = 0.70;
input int    EUR_ReversalRSIPeriod   = 14;
input int    EUR_ReversalEMAPeriod   = 20;
input int    EUR_ReversalMinScore    = 3;

input group "=== EURUSD TRAILING TP ==="
input bool   EUR_EnableTrailingTP         = true;
input double EUR_TrailingTP_StartR        = 1.0;
input double EUR_TrailingTP_DistanceATR   = 2.0;
input double EUR_TrailingTP_ProximityATR  = 0.3;
input int    EUR_TrailingTP_MaxExtensions = 20;

// GBPUSD starts with EURUSD-equivalent protection thresholds pending independent backtest calibration.

//====================================================================
// INPUTS — REVERSAL
//====================================================================
input group "=== REVERSAL ANALYSIS ==="
input ENUM_TIMEFRAMES ReversalTimeframe = PERIOD_M15;

//====================================================================
// STRUCTS
//====================================================================
struct SmartPositionState
{
   ulong    ticket;
   ulong    identifier;
   string   symbol;
   long     type;
   double   volume;

   double   entry;
   double   initialSL;
   double   initialRisk;

   double   peakProfit;
   double   peakR;
   double   currentR;

   double   originalTP;

   int      tpExtensionsCount;
   datetime lastTPModification;

   datetime lastModification;
   datetime lastCloseAttempt;

   bool     breakEvenActivated;
   bool     profitLockActivated;
   bool     trailingActivated;
   bool     tpTrailingActivated;

   bool     valid;
};

struct PositionOpenInfo
{
   ulong  position_id;
   ulong  deal_ticket;
   double open_price;
   double volume;
   double commission;
   long   open_time;
   long   position_type;
   bool   is_reversal;
};

//====================================================================
// GLOBAL STATE
//====================================================================
CTrade   trade;
bool     backend_ready        = false;
datetime last_poll            = 0;
datetime last_mgmt_poll       = 0;   // ✅ جديد
datetime last_sync_step_time  = 0;
ENUM_SYNC_STEP sync_step      = SYNC_IDLE;
datetime last_heartbeat_time  = 0;
datetime last_quote_sync_time = 0;
datetime last_management      = 0;
datetime last_history_sync     = 0;
datetime g_last_closed_sync[3][3];
datetime g_last_candle_attempt[3][3]; // EUR,GBP,XAU x direction,confirmation,entry
ulong    last_manage_ms       = 0;
ulong    last_diag_ms         = 0;

datetime g_last_trade_time_xau = 0;
datetime g_last_trade_time_eur = 0;
datetime g_last_trade_time_gbp = 0;

double   g_exec_mutex_token  = 0.0;
string   g_exec_mutex_key    = "";
string   g_last_risk_day     = "";

string   g_last_error        = "";
datetime g_last_error_time   = 0;
int      g_diag_managed      = 0;
int      g_diag_synced       = 0;
double   g_diag_best_r       = 0.0;
int      g_diag_tp_ext_total = 0;

// ✅ جديد: عدادات أوامر الإدارة
int      g_diag_mgmt_received = 0;
int      g_diag_mgmt_executed = 0;
int      g_diag_mgmt_failed   = 0;

// Chart indicators
int ema_handle = INVALID_HANDLE;
int rsi_handle = INVALID_HANDLE;
int adx_handle = INVALID_HANDLE;

// ATR handles
int atrHandleXAU = INVALID_HANDLE;
int atrHandleEUR = INVALID_HANDLE;
int atrHandleGBP = INVALID_HANDLE;

// Reversal handles
int rsiRevHandleXAU = INVALID_HANDLE;
int rsiRevHandleEUR = INVALID_HANDLE;
int rsiRevHandleGBP = INVALID_HANDLE;
int emaRevHandleXAU = INVALID_HANDLE;
int emaRevHandleEUR = INVALID_HANDLE;
int emaRevHandleGBP = INVALID_HANDLE;

// Trend handles
int adxTrendHandleXAU = INVALID_HANDLE;
int adxTrendHandleEUR = INVALID_HANDLE;
int adxTrendHandleGBP = INVALID_HANDLE;
int emaTrendHandleXAU = INVALID_HANDLE;
int emaTrendHandleEUR = INVALID_HANDLE;
int emaTrendHandleGBP = INVALID_HANDLE;

SmartPositionState positionStates[];

//====================================================================
// FORWARD DECLARATIONS
//====================================================================
void LogInfo(string msg);
void LogWarn(string msg);
void LogError(string msg);

string Canonical(string sym);
string BrokerSymbol(string canonical);
double SymbolSetting(string symbol, double goldValue, double eurValue);
int    SymbolSettingInt(string symbol, int goldValue, int eurValue);
bool   SymbolSettingBool(string symbol, bool goldValue, bool eurValue);

double NormalizePrice(string symbol, double price);

bool Http(string method, string endpoint, string body, string &out);
bool HttpWithRetry(string method, string endpoint, string body, string &out, int max_retries = 2);

string JStr(string j, string k);
double JNum(string j, string k);
int    ParseNextJsonObject(string json, int start_pos, string &out_obj);

bool SyncPositions();
bool SyncPendingOrders();
bool SyncSymbol(string symbol);
bool SyncHistoryDeals();
bool SyncHeartbeatAndAccount();
void SyncNewClosedCandles();
bool SyncOneClosedCandle(string symbol, ENUM_TIMEFRAMES timeframe);
bool SyncMarketQuotes();
bool PerformInitialSync();

void TrackPositions();
void ManagePositions();
void RunSyncStep();
void UpdateDiagnosticsPanel();
void DestroyDiagnosticsPanel();

// ✅ جديد
void PollPositionCommands();
void ExecutePositionCommand(string command_id, long position_ticket,
                            string symbol, string action,
                            double new_sl, double new_tp, double close_volume);
void ReportPositionCommand(string command_id, string status,
                           ulong position_ticket, int mt5_retcode,
                           string error_message,
                           double executed_sl = 0.0,
                           double executed_tp = 0.0,
                           double executed_volume = 0.0);

bool AcquireExecutionMutex();
void ReleaseExecutionMutex();
bool AcquireManagementMutex(ulong identifier, int ttl_seconds = 5);
void ReleaseManagementMutex(ulong identifier);

//====================================================================
// LOGGING
//====================================================================
void LogInfo(string msg)  { if(VerboseLogging) Print("ALQASEMY V15.5 [INFO] ",  msg); }
void LogWarn(string msg)  { Print("ALQASEMY V15.5 [WARN] ",  msg); }
void LogError(string msg)
{
   Print("ALQASEMY V15.5 [ERROR] ", msg);
   g_last_error      = msg;
   g_last_error_time = TimeCurrent();
}

//====================================================================
// MUTEX
//====================================================================
string MutexName()
{
   string server = AccountInfoString(ACCOUNT_SERVER);
   StringReplace(server, " ",  "_"); StringReplace(server, ".",  "_");
   StringReplace(server, "/",  "_"); StringReplace(server, "\\", "_");
   StringReplace(server, ":",  "_"); StringReplace(server, "*",  "_");
   StringReplace(server, "?",  "_"); StringReplace(server, "|",  "_");
   StringReplace(server, "\"", "_"); StringReplace(server, "<",  "_");
   StringReplace(server, ">",  "_");

   return StringFormat("ALQASEMY.MUTEX.%I64d.%s.%I64d",
                       (long)AccountInfoInteger(ACCOUNT_LOGIN), server, Magic);
}

ulong Fnv1a(string s)
{
   ulong hash = 1469598103934665603;
   int len = StringLen(s);
   for(int i = 0; i < len; i++)
   {
      hash ^= (ulong)StringGetCharacter(s, i);
      hash *= 1099511628211;
   }
   return hash;
}

double BuildInstanceToken()
{
   string source = StringFormat("%s|%I64d|%I64d|%I64u|%I64u",
                                EAId,
                                (long)AccountInfoInteger(ACCOUNT_LOGIN),
                                Magic,
                                (ulong)ChartID(),
                                GetTickCount64());
   double fraction = (double)(Fnv1a(source) % 900000000ULL) / 1000000000.0;
   if(fraction < 0.000001) fraction += 0.5;
   if(fraction > 0.999999) fraction -= 0.5;
   return fraction;
}

bool AcquireExecutionMutex()
{
   string key = g_exec_mutex_key;
   string lease_key = key + ".LEASE";
   if(!GlobalVariableCheck(key))       GlobalVariableSet(key, 0.0);
   if(!GlobalVariableCheck(lease_key)) GlobalVariableSet(lease_key, 0.0);

   datetime now_wall = TimeLocal();
   ulong    now_tick = GetTickCount64();

   double current_owner = GlobalVariableGet(key);
   double current_lease = GlobalVariableGet(lease_key);

   if(current_owner <= 0.0)
   {
      if(GlobalVariableSetOnCondition(key, g_exec_mutex_token, 0.0))
      {
         GlobalVariableSet(lease_key, (double)now_wall);
         return true;
      }
      return false;
   }

   if(MathAbs(current_owner - g_exec_mutex_token) < 1e-9)
   {
      GlobalVariableSet(lease_key, (double)now_wall);
      return true;
   }

   datetime lease_time = (datetime)current_lease;
   if(lease_time > 0)
   {
      if((long)(now_wall - lease_time) >= MutexTTLSeconds)
      {
         if(GlobalVariableSetOnCondition(key, g_exec_mutex_token, current_owner))
         {
            GlobalVariableSet(lease_key, (double)now_wall);
            return true;
         }
      }
   }
   else
   {
      string orphan_key = key + ".ORPHAN";
      if(!GlobalVariableCheck(orphan_key))
      {
         GlobalVariableSet(orphan_key, (double)now_tick);
         return false;
      }
      if(now_tick - (ulong)GlobalVariableGet(orphan_key) > 2000)
      {
         if(GlobalVariableSetOnCondition(key, g_exec_mutex_token, current_owner))
         {
            GlobalVariableSet(lease_key, (double)now_wall);
            GlobalVariableDel(orphan_key);
            return true;
         }
         GlobalVariableDel(orphan_key);
      }
   }
   return false;
}

void ReleaseExecutionMutex()
{
   string key = g_exec_mutex_key;
   string lease_key = key + ".LEASE";
   string orphan_key = key + ".ORPHAN";
   if(!GlobalVariableCheck(key)) return;

   double current = GlobalVariableGet(key);
   if(MathAbs(current - g_exec_mutex_token) < 1e-9)
   {
      GlobalVariableSetOnCondition(key, 0.0, current);
      GlobalVariableSet(lease_key, 0.0);
      if(GlobalVariableCheck(orphan_key)) GlobalVariableDel(orphan_key);
   }
}

string MgmtMutexKey(ulong identifier)
{
   return StringFormat("ALQASEMY.MGMT.%I64d.%I64d.%I64u",
                       (long)AccountInfoInteger(ACCOUNT_LOGIN),
                       Magic, identifier);
}

bool AcquireManagementMutex(ulong identifier, int ttl_seconds = 5)
{
   string key = MgmtMutexKey(identifier);
   if(!GlobalVariableCheck(key)) GlobalVariableSet(key, 0.0);

   datetime now_wall = TimeLocal();
   double current_owner = GlobalVariableGet(key);

   if(current_owner <= 0.0)
      return GlobalVariableSetOnCondition(key, g_exec_mutex_token, 0.0);

   if(MathAbs(current_owner - g_exec_mutex_token) < 1e-9)
      return true;

   string lease_key = key + ".LEASE";
   if(GlobalVariableCheck(lease_key))
   {
      datetime lease = (datetime)GlobalVariableGet(lease_key);
      if((long)(now_wall - lease) >= ttl_seconds)
         return GlobalVariableSetOnCondition(key, g_exec_mutex_token, current_owner);
   }
   return false;
}

void ReleaseManagementMutex(ulong identifier)
{
   string key = MgmtMutexKey(identifier);
   if(!GlobalVariableCheck(key)) return;
   double current = GlobalVariableGet(key);
   if(MathAbs(current - g_exec_mutex_token) < 1e-9)
      GlobalVariableSetOnCondition(key, 0.0, current);
}

//====================================================================
// SYMBOL UTILITIES
//====================================================================
string Canonical(string sym)
{
   string s = sym;
   StringToUpper(s);
   if(StringFind(s, "XAUUSD") == 0) return "XAUUSD";
   if(StringFind(s, "EURUSD") == 0) return "EURUSD";
   if(StringFind(s, "GBPUSD") == 0) return "GBPUSD";
   return s;
}

bool IsConfiguredSymbolEnabled(string canonical)
{
   canonical = Canonical(canonical);
   if(canonical == "EURUSD") return EnableEURUSDTrading && SymbolEUR != "";
   if(canonical == "GBPUSD") return EnableGBPUSDTrading && SymbolGBP != "";
   if(canonical == "XAUUSD") return EnableXAUUSDTrading && SymbolXAU != "";
   return false;
}

string BrokerSymbol(string canonical)
{
   canonical = Canonical(canonical);
   if(!IsConfiguredSymbolEnabled(canonical)) return "";
   if(canonical == "XAUUSD") return SymbolXAU;
   if(canonical == "EURUSD") return SymbolEUR;
   if(canonical == "GBPUSD") return SymbolGBP;
   return "";
}

double SymbolSetting(string symbol, double goldValue, double eurValue)
{
   string s = Canonical(symbol);
   if(s == "XAUUSD") return goldValue;
   // GBPUSD deliberately inherits EURUSD thresholds until separately calibrated.
   if(s == "EURUSD" || s == "GBPUSD") return eurValue;
   return 0.0;
}

int SymbolSettingInt(string symbol, int goldValue, int eurValue)
{
   return (int)SymbolSetting(symbol, (double)goldValue, (double)eurValue);
}

bool SymbolSettingBool(string symbol, bool goldValue, bool eurValue)
{
   string s = Canonical(symbol);
   if(s == "XAUUSD") return goldValue;
   // GBPUSD deliberately inherits EURUSD switches until separately calibrated.
   if(s == "EURUSD" || s == "GBPUSD") return eurValue;
   return false;
}

//====================================================================
// URL / HTTP
//====================================================================
string Url()
{
   string u = BackendURL;
   StringTrimLeft(u);
   StringTrimRight(u);
   while(StringLen(u) > 0 && StringGetCharacter(u, StringLen(u) - 1) == '/')
      u = StringSubstr(u, 0, StringLen(u) - 1);
   return u;
}

string Headers()
{
   return "Content-Type: application/json\r\n"
          "Accept: application/json\r\n"
          "X-MT5-Key: " + EAToken + "\r\n"
          "X-EA-Version: 15.5\r\n"
          "User-Agent: ALQASEMY-MT5-EA/15.5\r\n";
}

// MqlRates timestamps use broker-server time. Serialize them as explicit UTC.
// The offset is derived from the terminal's current server and GMT clocks.
int BrokerUtcOffsetSeconds()
{
   return (int)(TimeCurrent() - TimeGMT());
}

string IsoTime(datetime broker_time)
{
   datetime utc_time = broker_time - BrokerUtcOffsetSeconds();
   MqlDateTime d;
   TimeToStruct(utc_time, d);
   return StringFormat("%04d-%02d-%02dT%02d:%02d:%02dZ",
                       d.year, d.mon, d.day, d.hour, d.min, d.sec);
}

string BrokerLocalIsoTime(datetime broker_time)
{
   MqlDateTime d;
   TimeToStruct(broker_time, d);
   return StringFormat("%04d-%02d-%02dT%02d:%02d:%02d",
                       d.year, d.mon, d.day, d.hour, d.min, d.sec);
}

datetime ParseBrokerLocalIsoTime(string value)
{
   if(StringLen(value) < 19) return 0;
   string v = StringSubstr(value, 0, 19);
   StringReplace(v, "-", ".");
   StringReplace(v, "T", " ");
   return StringToTime(v);
}

string CandleTimestamp(datetime broker_time)
{
   if(BrokerServerTimeZone != "")
      return BrokerLocalIsoTime(broker_time);
   return IsoTime(broker_time);
}

string TimeframeName(ENUM_TIMEFRAMES timeframe)
{
   string tf = EnumToString(timeframe);
   StringReplace(tf, "PERIOD_", "");
   return tf;
}

datetime ParseIsoTime(string value)
{
   if(StringLen(value) < 19) return 0;
   // Backend timestamps are UTC (ISO-8601, normally ending in Z).
   // StringToTime interprets the date as terminal-local/server time, so
   // convert the UTC wall-clock value to broker time exactly once.
   string v = StringSubstr(value, 0, 19);
   StringReplace(v, "-", ".");
   StringReplace(v, "T", " ");
   datetime utc_time = StringToTime(v);
   if(utc_time <= 0) return 0;
   if(BackendSendsUTC)
      return utc_time + BrokerUtcOffsetSeconds();
   return utc_time;
}

string EscapeJson(string value)
{
   StringReplace(value, "\\", "\\\\");
   StringReplace(value, "\"", "\\\"");
   StringReplace(value, "\r", "\\r");
   StringReplace(value, "\n", "\\n");
   StringReplace(value, "\t", "\\t");
   return value;
}

bool Http(string method, string endpoint, string body, string &out)
{
   out = "";
   char data[], result[];
   string result_headers = "";
   int code = -1;

   if(method == "GET")
   {
      code = WebRequest("GET", Url() + endpoint, Headers(), HttpTimeoutMs,
                        data, result, result_headers);
   }
   else
   {
      ArrayResize(data, 0);
      if(body != "")
      {
         int written = StringToCharArray(body, data, 0, WHOLE_ARRAY, CP_UTF8);
         if(written > 0 && ArraySize(data) > 0)
            ArrayResize(data, ArraySize(data) - 1);
      }
      code = WebRequest(method, Url() + endpoint, Headers(), HttpTimeoutMs,
                        data, result, result_headers);
   }

   if(code < 200 || code >= 300)
   {
      LogError(StringFormat("HTTP FAILURE code=%d endpoint=%s", code, endpoint));
      return false;
   }

   if(ArraySize(result) > 0)
      out = CharArrayToString(result, 0, WHOLE_ARRAY, CP_UTF8);

   return true;
}

bool HttpWithRetry(string method, string endpoint, string body, string &out, int max_retries = 2)
{
   for(int attempt = 0; attempt <= max_retries; attempt++)
   {
      if(Http(method, endpoint, body, out)) return true;
      if(attempt < max_retries) Sleep(150);
   }
   return false;
}

//====================================================================
// JSON PARSER
//====================================================================
int ParseNextJsonObject(string json, int start_pos, string &out_obj)
{
   out_obj = "";
   int len = StringLen(json);
   int p = start_pos;

   while(p < len && StringGetCharacter(json, p) != '{') p++;
   if(p >= len) return -1;

   int obj_start = p;
   int depth = 0;
   bool in_string = false;
   bool escaped   = false;

   for(int i = p; i < len; i++)
   {
      ushort c = StringGetCharacter(json, i);
      if(escaped) { escaped = false; continue; }
      if(c == '\\') { escaped = true; continue; }
      if(c == '"')  { in_string = !in_string; continue; }

      if(!in_string)
      {
         if(c == '{') depth++;
         else if(c == '}')
         {
            depth--;
            if(depth == 0)
            {
               out_obj = StringSubstr(json, obj_start, i - obj_start + 1);
               return i + 1;
            }
         }
      }
   }
   return -1;
}

int SkipJsonSpaces(string j, int p)
{
   while(p < StringLen(j))
   {
      ushort c = StringGetCharacter(j, p);
      if(c != ' ' && c != '\t' && c != '\r' && c != '\n') break;
      p++;
   }
   return p;
}

string JStr(string j, string k)
{
   string q = "\"" + k + "\"";
   int key_pos = StringFind(j, q);
   if(key_pos < 0) return "";
   int colon = StringFind(j, ":", key_pos + StringLen(q));
   if(colon < 0) return "";
   int p = SkipJsonSpaces(j, colon + 1);
   if(p >= StringLen(j) || StringGetCharacter(j, p) != '"') return "";
   p++;
   string value = "";
   bool escaped = false;
   for(int i = p; i < StringLen(j); i++)
   {
      ushort c = StringGetCharacter(j, i);
      if(escaped)
      {
         if(c == 'n')       value += "\n";
         else if(c == 'r')  value += "\r";
         else if(c == 't')  value += "\t";
         else if(c == '"')  value += "\"";
         else if(c == '\\') value += "\\";
         else               value += CharToString((uchar)c);
         escaped = false;
         continue;
      }
      if(c == '\\') { escaped = true; continue; }
      if(c == '"')  return value;
      value += CharToString((uchar)c);
   }
   return "";
}

double JNum(string j, string k)
{
   string q = "\"" + k + "\"";
   int key_pos = StringFind(j, q);
   if(key_pos < 0) return 0;
   int colon = StringFind(j, ":", key_pos + StringLen(q));
   if(colon < 0) return 0;
   int p = SkipJsonSpaces(j, colon + 1);
   if(p >= StringLen(j)) return 0;
   int e = p;
   while(e < StringLen(j))
   {
      ushort c = StringGetCharacter(j, e);
      if(c == ',' || c == '}' || c == ']' || c == ' ' || c == '\t' || c == '\r' || c == '\n')
         break;
      e++;
   }
   if(e <= p) return 0;
   return StringToDouble(StringSubstr(j, p, e - p));
}

//====================================================================
// VALIDATION
//====================================================================
double NormalizePrice(string symbol, double price)
{
   if(price <= 0) return 0;
   double tick_size = SymbolInfoDouble(symbol, SYMBOL_TRADE_TICK_SIZE);
   int    digits    = (int)SymbolInfoInteger(symbol, SYMBOL_DIGITS);
   if(tick_size > 0) price = MathRound(price / tick_size) * tick_size;
   return NormalizeDouble(price, digits);
}

bool ValidateVolume(string symbol, double volume, string &reason)
{
   reason = "";
   double minv = SymbolInfoDouble(symbol, SYMBOL_VOLUME_MIN);
   double maxv = SymbolInfoDouble(symbol, SYMBOL_VOLUME_MAX);
   double step = SymbolInfoDouble(symbol, SYMBOL_VOLUME_STEP);

   if(minv <= 0 || maxv <= 0 || step <= 0) { reason = "INVALID_VOLUME_SPEC"; return false; }
   if(volume < minv - 1e-9 || volume > maxv + 1e-9) { reason = "VOLUME_OUT_OF_RANGE"; return false; }
   double steps = volume / step;
   if(MathAbs(steps - MathRound(steps)) > 1e-6) { reason = "VOLUME_STEP_MISMATCH"; return false; }
   return true;
}

bool IsTradingAllowedByBroker(string symbol, string side, string &reason)
{
   reason = "";
   long mode = SymbolInfoInteger(symbol, SYMBOL_TRADE_MODE);
   if(mode == SYMBOL_TRADE_MODE_DISABLED) { reason = "BROKER_SYMBOL_TRADING_DISABLED"; return false; }
   if(mode == SYMBOL_TRADE_MODE_CLOSEONLY){ reason = "BROKER_SYMBOL_CLOSE_ONLY";       return false; }
   if(side == "BUY" || side == "BUY_LIMIT" || side == "BUY_STOP")
   {
      if(mode == SYMBOL_TRADE_MODE_SHORTONLY) { reason = "BROKER_SYMBOL_SHORT_ONLY"; return false; }
   }
   else if(side == "SELL" || side == "SELL_LIMIT" || side == "SELL_STOP")
   {
      if(mode == SYMBOL_TRADE_MODE_LONGONLY) { reason = "BROKER_SYMBOL_LONG_ONLY"; return false; }
   }
   return true;
}

ENUM_ORDER_TYPE_FILLING GetFillingMode(string symbol, bool is_pending = false)
{
   long filling   = SymbolInfoInteger(symbol, SYMBOL_FILLING_MODE);
   long execution = SymbolInfoInteger(symbol, SYMBOL_TRADE_EXEMODE);
   if(is_pending) return ORDER_FILLING_RETURN;

   if(execution == SYMBOL_TRADE_EXECUTION_MARKET || execution == SYMBOL_TRADE_EXECUTION_EXCHANGE)
   {
      if((filling & SYMBOL_FILLING_IOC) != 0) return ORDER_FILLING_IOC;
      if((filling & SYMBOL_FILLING_FOK) != 0) return ORDER_FILLING_FOK;
      return ORDER_FILLING_FOK;
   }
   if((filling & SYMBOL_FILLING_FOK) != 0) return ORDER_FILLING_FOK;
   if((filling & SYMBOL_FILLING_IOC) != 0) return ORDER_FILLING_IOC;
   return ORDER_FILLING_RETURN;
}

bool ValidateProtection(string symbol, string side, double entry, double sl, double tp, string &reason)
{
   reason = "";
   if(entry <= 0) { reason = "ENTRY_REQUIRED"; return false; }
   if(sl <= 0 || tp <= 0) { reason = "SL_TP_REQUIRED"; return false; }

   double point     = SymbolInfoDouble(symbol, SYMBOL_POINT);
   double tick_size = SymbolInfoDouble(symbol, SYMBOL_TRADE_TICK_SIZE);
   long   stops     = SymbolInfoInteger(symbol, SYMBOL_TRADE_STOPS_LEVEL);
   long   freeze    = SymbolInfoInteger(symbol, SYMBOL_TRADE_FREEZE_LEVEL);

   if(point <= 0 || tick_size <= 0) { reason = "INVALID_PRICE_SPEC"; return false; }
   double minimum_distance = (MathMax((double)MathMax(stops, freeze), 1.0) + MinStopDistanceBuffer) * point;

   if(side == "BUY" || side == "BUY_LIMIT" || side == "BUY_STOP")
   {
      if(!(sl < entry && tp > entry)) { reason = "INVALID_BUY_PROTECTION"; return false; }
      if(entry - sl < minimum_distance || tp - entry < minimum_distance)
      { reason = "BUY_STOPS_TOO_CLOSE"; return false; }
   }
   else if(side == "SELL" || side == "SELL_LIMIT" || side == "SELL_STOP")
   {
      if(!(sl > entry && tp < entry)) { reason = "INVALID_SELL_PROTECTION"; return false; }
      if(sl - entry < minimum_distance || entry - tp < minimum_distance)
      { reason = "SELL_STOPS_TOO_CLOSE"; return false; }
   }
   else { reason = "INVALID_ORDER_TYPE"; return false; }
   return true;
}

int PipsToPoints(string symbol, double pips)
{
   double point = SymbolInfoDouble(symbol, SYMBOL_POINT);
   int digits = (int)SymbolInfoInteger(symbol, SYMBOL_DIGITS);
   if(point <= 0 || !MathIsValidNumber(pips) || pips < 0) return 0;
   double points_per_pip = (digits == 3 || digits == 5) ? 10.0 : 1.0;
   return (int)MathMax(0.0, MathRound(pips * points_per_pip));
}

bool ValidateMarketConditions(string symbol, string &reason)
{
   reason = "";
   if(!SymbolSelect(symbol, true)) { reason = "SYMBOL_NOT_AVAILABLE"; return false; }

   MqlTick tick;
   if(!SymbolInfoTick(symbol, tick)) { reason = "NO_TICK"; return false; }
   double point = SymbolInfoDouble(symbol, SYMBOL_POINT);
   int digits = (int)SymbolInfoInteger(symbol, SYMBOL_DIGITS);
   double pip_size = point * ((digits == 3 || digits == 5) ? 10.0 : 1.0);
   if(point <= 0 || pip_size <= 0 || tick.ask <= 0 || tick.bid <= 0 || tick.ask < tick.bid)
   { reason = "INVALID_QUOTE"; return false; }
   if(!MathIsValidNumber(MaxSpreadPips) || MaxSpreadPips <= 0
      || !MathIsValidNumber(MaxDeviationPips) || MaxDeviationPips <= 0)
   { reason = "INVALID_SPREAD_OR_DEVIATION_CONFIGURATION"; return false; }
   double spread_pips = (tick.ask - tick.bid) / pip_size;
   if(!MathIsValidNumber(spread_pips) || spread_pips < 0 || spread_pips > MaxSpreadPips)
   { reason = StringFormat("SPREAD_TOO_HIGH:%.2f_PIPS", spread_pips); return false; }

   double equity  = AccountInfoDouble(ACCOUNT_EQUITY);
   double balance = AccountInfoDouble(ACCOUNT_BALANCE);
   double margin  = AccountInfoDouble(ACCOUNT_MARGIN);

   if(equity <= 0 || balance <= 0) { reason = "INVALID_ACCOUNT"; return false; }
   if(margin > 0)
   {
      double margin_level = equity / margin * 100.0;
      if(margin_level < MinMarginLevelPct) { reason = "LOW_MARGIN_LEVEL"; return false; }
   }
   return true;
}

//====================================================================
// RISK STATE
//====================================================================
string CurrentDayKey()
{
   datetime now = TimeGMT();
   MqlDateTime d;
   TimeToStruct(now, d);
   return StringFormat("%04d%02d%02d", d.year, d.mon, d.day);
}

string RiskStateScope()
{
   // A login number can exist at multiple brokers/servers. Keep local risk
   // state isolated by account, server identity and EA magic number.
   string server = AccountInfoString(ACCOUNT_SERVER);
   ulong server_hash = Fnv1a(server);
   return IntegerToString((long)AccountInfoInteger(ACCOUNT_LOGIN)) + "."
          + IntegerToString((long)(server_hash % 2147483647)) + "."
          + IntegerToString(Magic);
}

string GVDailyKey()
{
   return "ALQASEMY." + RiskStateScope() + ".DAY";
}
string GVDailyStart()
{
   return "ALQASEMY." + RiskStateScope() + ".DAY_START";
}
string GVHighWater()
{
   return "ALQASEMY." + RiskStateScope() + ".HIGH_WATER";
}

void ResetDailyRiskState(bool force)
{
   string day = CurrentDayKey();
   if(!force && day == g_last_risk_day) return;
   g_last_risk_day = day;

   double equity = AccountInfoDouble(ACCOUNT_EQUITY);
   if(!GlobalVariableCheck(GVDailyKey()))
   {
      GlobalVariableSet(GVDailyKey(),   (double)TimeGMT());
      GlobalVariableSet(GVDailyStart(), equity);
      if(!GlobalVariableCheck(GVHighWater()))
         GlobalVariableSet(GVHighWater(), equity);
      return;
   }

   datetime stored_day_stamp = (datetime)GlobalVariableGet(GVDailyKey());
   datetime now_stamp        = TimeGMT();
   MqlDateTime a, b;
   TimeToStruct(stored_day_stamp, a);
   TimeToStruct(now_stamp, b);

   if(a.day != b.day || a.mon != b.mon || a.year != b.year)
   {
      GlobalVariableSet(GVDailyKey(),   (double)now_stamp);
      GlobalVariableSet(GVDailyStart(), equity);
      // Preserve all-time drawdown high-water across UTC day changes.
   }
}

void UpdateHighWater()
{
   double equity = AccountInfoDouble(ACCOUNT_EQUITY);
   if(equity <= 0) return;

   if(!GlobalVariableCheck(GVHighWater()))
   {
      GlobalVariableSet(GVHighWater(), equity);
      return;
   }

   double high = GlobalVariableGet(GVHighWater());
   if(equity > high) GlobalVariableSet(GVHighWater(), equity);
}

bool LocalDailyLossExceeded(string &reason)
{
   reason = "";
   double start  = GlobalVariableGet(GVDailyStart());
   double equity = AccountInfoDouble(ACCOUNT_EQUITY);
   if(start <= 0 || equity <= 0) { reason = "INVALID_LOCAL_RISK_STATE"; return true; }
   double loss_pct = (start - equity) / start * 100.0;
   if(loss_pct >= MaxDailyLossPct)
   { reason = StringFormat("EA_DAILY_LOSS_LIMIT:%.2f%%", loss_pct); return true; }
   return false;
}

bool LocalDrawdownExceeded(string &reason)
{
   reason = "";
   double high   = GlobalVariableGet(GVHighWater());
   double equity = AccountInfoDouble(ACCOUNT_EQUITY);
   if(high <= 0 || equity <= 0) { reason = "INVALID_LOCAL_DRAWDOWN_STATE"; return true; }
   double dd = (high - equity) / high * 100.0;
   if(dd >= MaxDrawdownPct)
   { reason = StringFormat("EA_DRAWDOWN_LIMIT:%.2f%%", dd); return true; }
   return false;
}

bool ComputeEstimatedLoss(string symbol, string side, double volume,
                          double entry, double sl,
                          double &out_loss, string &reason)
{
   reason = ""; out_loss = 0.0;
   ENUM_ORDER_TYPE otype = (side == "BUY" || side == "BUY_LIMIT" || side == "BUY_STOP")
                            ? ORDER_TYPE_BUY : ORDER_TYPE_SELL;

   double profit = 0.0;
   if(OrderCalcProfit(otype, symbol, volume, entry, sl, profit))
   {
      out_loss = MathAbs(profit);
      return true;
   }

   if(!UseManualRiskFallback) { reason = "ORDER_CALC_PROFIT_FAILED"; return false; }

   double tick_size       = SymbolInfoDouble(symbol, SYMBOL_TRADE_TICK_SIZE);
   double tick_value_loss = SymbolInfoDouble(symbol, SYMBOL_TRADE_TICK_VALUE_LOSS);
   if(tick_value_loss <= 0) tick_value_loss = SymbolInfoDouble(symbol, SYMBOL_TRADE_TICK_VALUE);
   if(tick_size <= 0 || tick_value_loss <= 0) { reason = "CANNOT_COMPUTE_RISK"; return false; }

   double distance = MathAbs(entry - sl);
   double ticks    = distance / tick_size;
   out_loss        = ticks * tick_value_loss * volume;
   return true;
}

bool ValidateRisk(string symbol, string side, double volume, double entry, double sl, string &reason)
{
   reason = "";
   string risk_reason;
   if(LocalDailyLossExceeded(risk_reason)) { reason = risk_reason; return false; }
   if(LocalDrawdownExceeded(risk_reason))  { reason = risk_reason; return false; }

   double equity = AccountInfoDouble(ACCOUNT_EQUITY);
   if(equity <= 0) { reason = "INVALID_EQUITY"; return false; }

   double estimated_loss = 0.0;
   if(!ComputeEstimatedLoss(symbol, side, volume, entry, sl, estimated_loss, risk_reason))
   { reason = risk_reason; return false; }

   double max_loss = equity * (MaxRiskPerTradePct / 100.0);
   if(estimated_loss > max_loss * 1.05)
   { reason = StringFormat("EA_RISK_LIMIT:%.2f>%.2f", estimated_loss, max_loss); return false; }
   return true;
}

//====================================================================
// EXPOSURE
//====================================================================
int CountPositionsByScope(ENUM_POSITION_SCOPE scope)
{
   int count = 0;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      if(PositionGetTicket(i) <= 0) continue;
      if(scope == EA_POSITIONS_ONLY && PositionGetInteger(POSITION_MAGIC) != Magic) continue;
      count++;
   }
   return count;
}

int CountPositionsBySymbolAndScope(string symbol, ENUM_POSITION_SCOPE scope)
{
   int count = 0;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      if(PositionGetTicket(i) <= 0) continue;
      if(scope == EA_POSITIONS_ONLY && PositionGetInteger(POSITION_MAGIC) != Magic) continue;
      if(PositionGetString(POSITION_SYMBOL) != symbol) continue;
      count++;
   }
   return count;
}

int OurOpenPositionsTotal() { return CountPositionsByScope(EA_POSITIONS_ONLY); }
int OurOpenPositionsForSymbol(string symbol) { return CountPositionsBySymbolAndScope(symbol, EA_POSITIONS_ONLY); }

int OurPendingTotal()
{
   int count = 0;
   for(int i = OrdersTotal() - 1; i >= 0; i--)
   {
      ulong t = OrderGetTicket(i);
      if(t == 0) continue;
      if(OrderGetInteger(ORDER_MAGIC) != Magic) continue;
      count++;
   }
   return count;
}

int OurPendingForSymbol(string symbol)
{
   int count = 0;
   for(int i = OrdersTotal() - 1; i >= 0; i--)
   {
      ulong t = OrderGetTicket(i);
      if(t == 0) continue;
      if(OrderGetInteger(ORDER_MAGIC) != Magic) continue;
      if(OrderGetString(ORDER_SYMBOL) != symbol) continue;
      count++;
   }
   return count;
}

bool HasSamePending(string symbol, string side, double entry)
{
   double tick_size = SymbolInfoDouble(symbol, SYMBOL_TRADE_TICK_SIZE);
   double point     = SymbolInfoDouble(symbol, SYMBOL_POINT);
   double epsilon   = tick_size > 0 ? tick_size * 0.5 : point;

   for(int i = OrdersTotal() - 1; i >= 0; i--)
   {
      ulong ticket = OrderGetTicket(i);
      if(ticket == 0) continue;
      if(OrderGetString(ORDER_SYMBOL) != symbol) continue;

      ENUM_ORDER_TYPE type = (ENUM_ORDER_TYPE)OrderGetInteger(ORDER_TYPE);
      if(side == "BUY_LIMIT"  && type != ORDER_TYPE_BUY_LIMIT)  continue;
      if(side == "SELL_LIMIT" && type != ORDER_TYPE_SELL_LIMIT) continue;
      if(side == "BUY_STOP"   && type != ORDER_TYPE_BUY_STOP)   continue;
      if(side == "SELL_STOP"  && type != ORDER_TYPE_SELL_STOP)  continue;

      if(MathAbs(OrderGetDouble(ORDER_PRICE_OPEN) - entry) <= epsilon) return true;
   }
   return false;
}

bool HasSamePositionDirection(string symbol, string side)
{
   long wanted = (side == "BUY" || side == "BUY_LIMIT" || side == "BUY_STOP")
                 ? POSITION_TYPE_BUY : POSITION_TYPE_SELL;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      if(PositionGetTicket(i) > 0 && PositionGetString(POSITION_SYMBOL) == symbol)
         if(PositionGetInteger(POSITION_TYPE) == wanted) return true;
   }
   return false;
}

//====================================================================
// COMMAND REPORTING
//====================================================================
string NormalizeFeedPart(string value)
{
   StringToLower(value);
   string out=""; bool dash=false;
   for(int i=0;i<StringLen(value);i++)
   {
      ushort ch=StringGetCharacter(value,i);
      if((ch>='a'&&ch<='z')||(ch>='0'&&ch<='9')) {out+=StringSubstr(value,i,1);dash=false;}
      else if(out!=""&&!dash) {out+="-";dash=true;}
   }
   while(StringLen(out)>0&&StringSubstr(out,StringLen(out)-1,1)=="-")
      out=StringSubstr(out,0,StringLen(out)-1);
   return out;
}
string BrokerFeedKey()
{
   return "mt5:"+NormalizeFeedPart(AccountInfoString(ACCOUNT_COMPANY))+":"+
          NormalizeFeedPart(AccountInfoString(ACCOUNT_SERVER));
}
string UrlEncodeQuery(string value)
{
   string encoded="";
   for(int i=0;i<StringLen(value);i++)
   {
      ushort ch=StringGetCharacter(value,i);
      if((ch>='a'&&ch<='z')||(ch>='A'&&ch<='Z')||(ch>='0'&&ch<='9')||
         ch=='-'||ch=='_'||ch=='.'||ch=='~') encoded+=StringSubstr(value,i,1);
      else encoded+=StringFormat("%%%02X",(int)ch);
   }
   return encoded;
}
string CommandTag(string command_id)
{
   string id = command_id;
   if(StringLen(id) > 24) id = StringSubstr(id, 0, 24);
   return "AQ|" + id;
}

// ✅ محدث: يرسل mt5_retcode
void Report(string command_id, string status,
            ulong order_ticket, ulong deal_ticket,
            string message, double fill_price, double executed_volume,
            int mt5_retcode = 0)
{
   if(command_id == "") return;
   string out;
   string body = StringFormat(
      "{\"status\":\"%s\",\"mt5_order_ticket\":%I64d,\"mt5_deal_ticket\":%I64d,"
      "\"fill_price\":%.10f,\"executed_volume\":%.8f,\"mt5_retcode\":%d,"
      "\"error_message\":\"%s\",\"ea_id\":\"%s\",\"account_number\":%I64d,"
      "\"broker\":\"%s\",\"server\":\"%s\"}",
      EscapeJson(status),(long)order_ticket,(long)deal_ticket,fill_price,
      executed_volume,mt5_retcode,EscapeJson(message),EscapeJson(EAId),
      (long)AccountInfoInteger(ACCOUNT_LOGIN),
      EscapeJson(AccountInfoString(ACCOUNT_COMPANY)),EscapeJson(AccountInfoString(ACCOUNT_SERVER))
   );
   HttpWithRetry("POST","/api/v1/mt5/commands/"+command_id+"/report",body,out,2);
}

void ReportTPExtension(string symbol, ulong identifier, int ext_count,
                       double old_tp, double new_tp)
{
   if(!ReportTPExtensions) return;

   string out;
   string body = StringFormat(
      "{\"account_number\":%I64d,\"broker\":\"%s\",\"server\":\"%s\",\"ea_id\":\"%s\",\"magic\":%I64d,"
      "\"position_identifier\":%I64u,\"symbol\":\"%s\","
      "\"tp_extension_count\":%d,\"old_tp\":%.10f,\"new_tp\":%.10f}",
      (long)AccountInfoInteger(ACCOUNT_LOGIN), EscapeJson(AccountInfoString(ACCOUNT_COMPANY)), EscapeJson(AccountInfoString(ACCOUNT_SERVER)), EscapeJson(EAId), Magic,
      identifier, EscapeJson(Canonical(symbol)), ext_count, old_tp, new_tp
   );
   HttpWithRetry("POST", "/api/v1/mt5/positions/tp-extension", body, out, 1);
}

// ✅ جديد: تقرير أمر إدارة صفقة
void ReportPositionCommand(string command_id, string status,
                           ulong position_ticket, int mt5_retcode,
                           string error_message,
                           double executed_sl = 0.0,
                           double executed_tp = 0.0,
                           double executed_volume = 0.0)
{
   if(command_id == "") return;
   long account_number = (long)AccountInfoInteger(ACCOUNT_LOGIN);
   string body = StringFormat(
      "{\"status\":\"%s\",\"position_ticket\":%I64d,\"mt5_retcode\":%d,"
      "\"error_message\":\"%s\",\"executed_sl\":%.10f,\"executed_tp\":%.10f,"
      "\"executed_volume\":%.8f,\"ea_id\":\"%s\",\"account_number\":%I64d,"
      "\"broker\":\"%s\",\"server\":\"%s\"}",
      EscapeJson(status),(long)position_ticket,mt5_retcode,EscapeJson(error_message),
      executed_sl,executed_tp,executed_volume,EscapeJson(EAId),account_number,
      EscapeJson(AccountInfoString(ACCOUNT_COMPANY)),EscapeJson(AccountInfoString(ACCOUNT_SERVER))
   );
   string out;
   HttpWithRetry("POST","/api/v1/mt5/position-commands/"+command_id+"/report",body,out,2);
}

bool FindCommandExecution(string command_id, ulong &out_order, ulong &out_deal,
                          double &out_price, double &out_vol)
{
   out_order = 0; out_deal = 0; out_price = 0.0; out_vol = 0.0;
   if(command_id == "") return false;
   string tag = CommandTag(command_id);

   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong pos_ticket = PositionGetTicket(i);
      if(pos_ticket == 0) continue;
      if(StringFind(PositionGetString(POSITION_COMMENT), tag) < 0) continue;

      out_order = (ulong)PositionGetInteger(POSITION_IDENTIFIER);
      out_price = PositionGetDouble(POSITION_PRICE_OPEN);
      out_vol   = PositionGetDouble(POSITION_VOLUME);
      return true;
   }

   for(int i = OrdersTotal() - 1; i >= 0; i--)
   {
      ulong ticket = OrderGetTicket(i);
      if(ticket == 0) continue;
      if(StringFind(OrderGetString(ORDER_COMMENT), tag) < 0) continue;

      out_order = ticket;
      out_price = OrderGetDouble(ORDER_PRICE_OPEN);
      out_vol   = OrderGetDouble(ORDER_VOLUME_CURRENT);
      return true;
   }

   datetime from = TimeCurrent() - 3600;
   if(HistorySelect(from, TimeCurrent() + 60))
   {
      for(int i = HistoryOrdersTotal() - 1; i >= 0; i--)
      {
         ulong ticket = HistoryOrderGetTicket(i);
         if(ticket == 0) continue;
         if(StringFind(HistoryOrderGetString(ticket, ORDER_COMMENT), tag) < 0) continue;

         out_order = ticket;
         out_vol   = HistoryOrderGetDouble(ticket, ORDER_VOLUME_INITIAL);
         out_price = HistoryOrderGetDouble(ticket, ORDER_PRICE_OPEN);
         return true;
      }
   }
   return false;
}

//====================================================================
// EXECUTION (فتح صفقات جديدة)
//====================================================================
bool Execute(string command_id, string side, string canonical,
             double volume, double entry_price, double sl, double tp)
{
   StringToUpper(side);
   string   symbol   = BrokerSymbol(canonical);
   datetime now_time = TimeCurrent();

   if(command_id == "") return false;
   if(!IsConfiguredSymbolEnabled(canonical))
   { Report(command_id, "ignored", 0, 0, "SYMBOL_DISABLED_BY_EA_CONFIG", 0, 0); return true; }
   if(symbol == "") { Report(command_id, "failed", 0, 0, "SYMBOL_EMPTY", 0, 0); return false; }

   if(canonical == "XAUUSD" && (now_time - g_last_trade_time_xau) < TradeCooldownSeconds)
   { Report(command_id, "ignored", 0, 0, "COOLDOWN_ACTIVE", 0, 0); return true; }
   if(canonical == "EURUSD" && (now_time - g_last_trade_time_eur) < TradeCooldownSeconds)
   { Report(command_id, "ignored", 0, 0, "COOLDOWN_ACTIVE", 0, 0); return true; }
   if(canonical == "GBPUSD" && (now_time - g_last_trade_time_gbp) < TradeCooldownSeconds)
   { Report(command_id, "ignored", 0, 0, "COOLDOWN_ACTIVE", 0, 0); return true; }

   if(canonical == "XAUUSD" && volume > MaxGoldVolume)
   { Report(command_id, "ignored", 0, 0, "GOLD_VOLUME_LIMIT_EXCEEDED", 0, 0); return true; }

   if(!SymbolSelect(symbol, true))
   { Report(command_id, "failed", 0, 0, "SYMBOL_NOT_AVAILABLE", 0, 0); return false; }

   if(!AllowTrading)
   { Report(command_id, "ignored", 0, 0, "TRADING_DISABLED", 0, 0); return true; }

   ulong rec_order, rec_deal; double rec_price, rec_vol;
   if(FindCommandExecution(command_id, rec_order, rec_deal, rec_price, rec_vol))
   {
      Report(command_id, "ignored", rec_order, rec_deal,
             "COMMAND_ALREADY_EXECUTED_OR_PRESENT", rec_price, rec_vol);
      return true;
   }

   string reason;
   if(LocalDailyLossExceeded(reason) || LocalDrawdownExceeded(reason))
   { Report(command_id, "ignored", 0, 0, reason, 0, 0); return true; }

   if(OurOpenPositionsTotal() >= MaxOpenPositionsTotal)
   { Report(command_id, "ignored", 0, 0, "MAX_OPEN_POSITIONS", 0, 0); return true; }

   if(OurOpenPositionsForSymbol(symbol) >= MaxOpenPositionsPerSymbol)
   { Report(command_id, "ignored", 0, 0, "MAX_OPEN_POSITIONS_SYMBOL", 0, 0); return true; }

   if(OurPendingTotal() >= MaxPendingOrdersTotal)
   { Report(command_id, "ignored", 0, 0, "MAX_PENDING_ORDERS", 0, 0); return true; }

   if(side == "BUY" || side == "SELL")
   {
      if(HasSamePositionDirection(symbol, side))
      { Report(command_id, "ignored", 0, 0, "DUPLICATE_POSITION", 0, 0); return true; }
   }
   else
   {
      if(OurPendingForSymbol(symbol) >= MaxPendingOrdersPerSymbol ||
         HasSamePending(symbol, side, entry_price))
      { Report(command_id, "ignored", 0, 0, "DUPLICATE_OR_MAX_PENDING", 0, 0); return true; }
   }

   if(!ValidateVolume(symbol, volume, reason) ||
      !IsTradingAllowedByBroker(symbol, side, reason) ||
      !ValidateMarketConditions(symbol, reason))
   { Report(command_id, "ignored", 0, 0, reason, 0, 0); return true; }

   MqlTick tick;
   if(!SymbolInfoTick(symbol, tick))
   { Report(command_id, "failed", 0, 0, "NO_TICK", 0, 0); return false; }

   double execution_entry = entry_price;
   if(side == "BUY")  execution_entry = tick.ask;
   if(side == "SELL") execution_entry = tick.bid;

   execution_entry = NormalizePrice(symbol, execution_entry);
   sl              = NormalizePrice(symbol, sl);
   tp              = NormalizePrice(symbol, tp);
   if(side != "BUY" && side != "SELL")
      entry_price  = NormalizePrice(symbol, entry_price);

   double protection_entry = (side == "BUY" || side == "SELL") ? execution_entry : entry_price;
   if(!ValidateProtection(symbol, side, protection_entry, sl, tp, reason))
   { Report(command_id, "failed", 0, 0, reason, 0, 0); return false; }

   if(!ValidateRisk(symbol, side, volume, protection_entry, sl, reason))
   { Report(command_id, "ignored", 0, 0, reason, 0, 0); return true; }

   MqlTradeRequest      request;
   MqlTradeResult       result;
   MqlTradeCheckResult  check;
   ZeroMemory(request); ZeroMemory(result); ZeroMemory(check);

   request.magic        = Magic;
   request.symbol       = symbol;
   request.volume       = volume;
   request.deviation    = (ulong)PipsToPoints(symbol, MaxDeviationPips);
   request.sl           = sl;
   request.tp           = tp;
   request.comment      = CommandTag(command_id);
   request.type_filling = GetFillingMode(symbol, (side != "BUY" && side != "SELL"));

   if(side == "BUY")
   { request.action = TRADE_ACTION_DEAL;    request.type = ORDER_TYPE_BUY;        request.price = execution_entry; }
   else if(side == "SELL")
   { request.action = TRADE_ACTION_DEAL;    request.type = ORDER_TYPE_SELL;       request.price = execution_entry; }
   else if(side == "BUY_LIMIT")
   { request.action = TRADE_ACTION_PENDING; request.type = ORDER_TYPE_BUY_LIMIT;  request.price = entry_price; request.type_time = ORDER_TIME_GTC; }
   else if(side == "SELL_LIMIT")
   { request.action = TRADE_ACTION_PENDING; request.type = ORDER_TYPE_SELL_LIMIT; request.price = entry_price; request.type_time = ORDER_TIME_GTC; }
   else if(side == "BUY_STOP")
   { request.action = TRADE_ACTION_PENDING; request.type = ORDER_TYPE_BUY_STOP;   request.price = entry_price; request.type_time = ORDER_TIME_GTC; }
   else if(side == "SELL_STOP")
   { request.action = TRADE_ACTION_PENDING; request.type = ORDER_TYPE_SELL_STOP;  request.price = entry_price; request.type_time = ORDER_TIME_GTC; }
   else
   { Report(command_id, "failed", 0, 0, "UNSUPPORTED_ORDER_TYPE", 0, 0); return false; }

   if(!OrderCheck(request, check))
   {
      Report(command_id, "failed", 0, 0,
             StringFormat("OrderCheck failed: %s", check.comment),
             0, 0, (int)check.retcode);
      return false;
   }
   if(check.retcode != 0 &&
      check.retcode != TRADE_RETCODE_DONE &&
      check.retcode != TRADE_RETCODE_PLACED &&
      check.retcode != TRADE_RETCODE_DONE_PARTIAL)
   {
      Report(command_id, "failed", 0, 0,
             StringFormat("ORDERCHECK_REJECTED: %s", check.comment),
             0, 0, (int)check.retcode);
      return false;
   }
   if(check.margin > 0 &&
      (!MathIsValidNumber(check.margin_level) || check.margin_level < MinMarginLevelPct))
   {
      Report(command_id, "ignored", 0, 0,
             "PROJECTED_MARGIN_LEVEL_TOO_LOW",
             0, 0, (int)check.retcode);
      return true;
   }

   if(!OrderSend(request, result))
   { Report(command_id, "failed", result.order, result.deal, "OrderSend failed", 0, result.volume, (int)result.retcode); return false; }

   if(result.retcode != TRADE_RETCODE_DONE &&
      result.retcode != TRADE_RETCODE_PLACED &&
      result.retcode != TRADE_RETCODE_DONE_PARTIAL)
   { Report(command_id, "failed", result.order, result.deal, "TRADE REJECTED", 0, result.volume, (int)result.retcode); return false; }

   if(canonical == "XAUUSD") g_last_trade_time_xau = TimeCurrent();
   if(canonical == "EURUSD") g_last_trade_time_eur = TimeCurrent();
   if(canonical == "GBPUSD") g_last_trade_time_gbp = TimeCurrent();

   double fill = result.price > 0 ? result.price : protection_entry;
   if(result.retcode == TRADE_RETCODE_PLACED)
   {
      Report(command_id, "placed", result.order, result.deal, "PENDING_ORDER_PLACED", fill, result.volume, (int)result.retcode);
      return true;
   }

   Report(command_id,
          result.retcode == TRADE_RETCODE_DONE_PARTIAL ? "partial" : "executed",
          result.order, result.deal, result.comment, fill, result.volume,
          (int)result.retcode);
   return true;
}

//====================================================================
// COMMAND POLLING (فتح صفقات جديدة)
//====================================================================
bool CommandAgeValid(double created_epoch, double expires_epoch,
                     string &status, string &reason)
{
   status = ""; reason = "";
   datetime now = TimeGMT();

   if(created_epoch > 0)
   {
      double age = (double)now - created_epoch;
      if(age < MinCommandAgeSeconds) { status = "ignored"; reason = "COMMAND_TOO_NEW";  return false; }
      if(age > MaxCommandAgeSeconds) { status = "expired"; reason = "COMMAND_EXPIRED";  return false; }
   }

   if(expires_epoch > 0)
   {
      if((double)now >= expires_epoch) { status = "expired"; reason = "COMMAND_EXPIRED"; return false; }
   }
   return true;
}

// ✅ محدث: يرسل account_number في URL
void Poll()
{
   if(!backend_ready) return;

   long account_number = (long)AccountInfoInteger(ACCOUNT_LOGIN);
   string endpoint = StringFormat(
      "/api/v1/mt5/commands?limit=10&account_number=%I64d&ea_id=%s&broker=%s&server=%s",
      account_number,EAId,UrlEncodeQuery(AccountInfoString(ACCOUNT_COMPANY)),
      UrlEncodeQuery(AccountInfoString(ACCOUNT_SERVER))
   );

   string response;
   if(!Http("GET", endpoint, "", response)) return;

   int p = 0, processed = 0;
   string object;

   while((p = ParseNextJsonObject(response, p, object)) > 0)
   {
      string id = JStr(object, "id");
      if(id == "") id = JStr(object, "command_id");

      string symbol = Canonical(JStr(object, "symbol"));
      string side   = JStr(object, "order_type");
      if(side == "") side = JStr(object, "side");
      StringToUpper(side);

      double volume = JNum(object, "lot_size");
      if(volume <= 0) volume = JNum(object, "volume");

      double entry = JNum(object, "entry_price");
      double sl    = JNum(object, "stop_loss");
      if(sl <= 0) sl = JNum(object, "sl");
      double tp    = JNum(object, "take_profit");
      if(tp <= 0) tp = JNum(object, "tp");

      double created_epoch = JNum(object, "created_epoch");
      double expires_epoch = JNum(object, "expires_epoch");

      if(id == "" || symbol == "" || volume <= 0) continue;

      string age_status, age_reason;
      if(!CommandAgeValid(created_epoch, expires_epoch, age_status, age_reason))
      {
         Report(id, age_status, 0, 0, age_reason, 0, 0);
         continue;
      }

      ulong ro, rd; double rp, rv;
      if(FindCommandExecution(id, ro, rd, rp, rv))
      {
         Report(id, "ignored", ro, rd, "COMMAND_ALREADY_EXECUTED_OR_PRESENT", rp, rv);
         continue;
      }

      if(!AcquireExecutionMutex()) break;

      bool keep_lock = true;
      if(FindCommandExecution(id, ro, rd, rp, rv))
      {
         Report(id, "ignored", ro, rd, "COMMAND_ALREADY_PRESENT_AFTER_LOCK", rp, rv);
         keep_lock = false;
      }

      if(keep_lock)
      {
         string ack;
         // ✅ إضافة account_number في ACK
         string ack_body = StringFormat(
            "{\"ea_id\":\"%s\",\"account_number\":%I64d,\"broker\":\"%s\",\"server\":\"%s\"}",
            EscapeJson(EAId),account_number,
            EscapeJson(AccountInfoString(ACCOUNT_COMPANY)),EscapeJson(AccountInfoString(ACCOUNT_SERVER))
            );
         if(Http("POST", "/api/v1/mt5/commands/" + id + "/ack", ack_body, ack))
         {
            Execute(id, side, symbol, volume, entry, sl, tp);
            processed++;
         }
      }

      ReleaseExecutionMutex();
      if(processed >= 10) break;
   }
}

//====================================================================
// ✅ جديد: POLL POSITION MANAGEMENT COMMANDS
//====================================================================
void PollPositionCommands()
{
   if(!backend_ready) return;
   if(!EnablePositionMgmtPoll) return;

   long account_number = (long)AccountInfoInteger(ACCOUNT_LOGIN);
   string endpoint = StringFormat(
      "/api/v1/mt5/position-commands?limit=10&account_number=%I64d&ea_id=%s&broker=%s&server=%s",
      account_number,EAId,UrlEncodeQuery(AccountInfoString(ACCOUNT_COMPANY)),
      UrlEncodeQuery(AccountInfoString(ACCOUNT_SERVER))
   );

   string response;
   if(!Http("GET", endpoint, "", response)) return;

   int p = 0, processed = 0;
   string object;

   while((p = ParseNextJsonObject(response, p, object)) > 0)
   {
      string id = JStr(object, "id");
      if(id == "") id = JStr(object, "command_id");

      long   position_ticket = (long)JNum(object, "position_ticket");
      string symbol          = Canonical(JStr(object, "symbol"));
      string action          = JStr(object, "action");
      StringToUpper(action);

      double new_sl       = JNum(object, "new_sl");
      double new_tp       = JNum(object, "new_tp");
      double close_volume = JNum(object, "close_volume");

      if(id == "" || position_ticket <= 0 || action == "") continue;

      // ACK
      string ack;
      string ack_body = StringFormat(
         "{\"ea_id\":\"%s\",\"account_number\":%I64d,\"broker\":\"%s\",\"server\":\"%s\"}",
         EscapeJson(EAId),account_number,
         EscapeJson(AccountInfoString(ACCOUNT_COMPANY)),EscapeJson(AccountInfoString(ACCOUNT_SERVER))
         );
      if(!Http("POST", "/api/v1/mt5/position-commands/" + id + "/ack",
               ack_body, ack))
         continue;

      g_diag_mgmt_received++;

      ExecutePositionCommand(id, position_ticket, symbol, action,
                             new_sl, new_tp, close_volume);
      processed++;

      if(processed >= 10) break;
   }
}

//====================================================================
// ✅ جديد: EXECUTE POSITION MANAGEMENT COMMAND
//====================================================================
void ExecutePositionCommand(string command_id, long position_ticket,
                            string symbol, string action,
                            double new_sl, double new_tp, double close_volume)
{
   ulong ticket = (ulong)position_ticket;

   if(!PositionSelectByTicket(ticket))
   {
      ReportPositionCommand(command_id, "failed", ticket, 0,
                            "POSITION_NOT_FOUND");
      g_diag_mgmt_failed++;
      return;
   }

   // التحقق من الملكية
   if(ManagementScope == EA_POSITIONS_ONLY &&
      PositionGetInteger(POSITION_MAGIC) != Magic)
   {
      ReportPositionCommand(command_id, "rejected", ticket, 0,
                            "MAGIC_MISMATCH");
      g_diag_mgmt_failed++;
      return;
   }

   ulong identifier = (ulong)PositionGetInteger(POSITION_IDENTIFIER);
   int deviation_points = PipsToPoints(symbol, MaxDeviationPips);
   if(deviation_points <= 0)
   {
      ReportPositionCommand(command_id, "failed", ticket, 0,
                            "INVALID_DEVIATION_CONFIGURATION");
      g_diag_mgmt_failed++;
      return;
   }
   trade.SetDeviationInPoints((ulong)deviation_points);

   // ACQUIRE MGMT MUTEX
   if(!AcquireManagementMutex(identifier, 10))
   {
      ReportPositionCommand(command_id, "failed", ticket, 0,
                            "MUTEX_BUSY");
      g_diag_mgmt_failed++;
      return;
   }

   string status      = "failed";
   int    retcode     = 0;
   double executed_sl = 0.0;
   double executed_tp = 0.0;
   double executed_vol= 0.0;
   string error_msg   = "";

   // ==================================================
   // MODIFY_SL_TP / MOVE_TO_BREAKEVEN / TRAILING_STOP
   // ==================================================
   if(action == "MODIFY_SL_TP" ||
      action == "MOVE_TO_BREAKEVEN" ||
      action == "TRAILING_STOP")
   {
      double current_sl = PositionGetDouble(POSITION_SL);
      double current_tp = PositionGetDouble(POSITION_TP);
      double final_sl   = (new_sl > 0) ? new_sl : current_sl;
      double final_tp   = (new_tp > 0) ? new_tp : current_tp;

      if(final_sl <= 0)
      {
         error_msg = "INVALID_NEW_SL";
      }
      else
      {
         // التحقق من أن التعديل في الاتجاه الصحيح
         long pos_type = PositionGetInteger(POSITION_TYPE);
         bool valid_direction = true;

         if(pos_type == POSITION_TYPE_BUY)
         {
            if(current_sl > 0 && final_sl <= current_sl)
               valid_direction = false;
         }
         else
         {
            if(current_sl > 0 && final_sl >= current_sl)
               valid_direction = false;
         }

         if(!valid_direction)
         {
            error_msg = "SL_NOT_MORE_PROTECTIVE";
         }
         else
         {
            final_sl = NormalizePrice(symbol, final_sl);
            final_tp = NormalizePrice(symbol, final_tp);

            bool sent = trade.PositionModify(ticket, final_sl, final_tp);
            retcode   = (int)trade.ResultRetcode();

            if(sent && (retcode == TRADE_RETCODE_DONE ||
                        retcode == TRADE_RETCODE_NO_CHANGES))
            {
               if(PositionSelectByTicket(ticket))
               {
                  executed_sl = PositionGetDouble(POSITION_SL);
                  executed_tp = PositionGetDouble(POSITION_TP);
                  status      = "executed";
                  g_diag_mgmt_executed++;
               }
               else
               {
                  error_msg = "POSITION_LOST_AFTER_MODIFY";
               }
            }
            else
            {
               error_msg = StringFormat("MODIFY_FAILED_retcode=%d", retcode);
            }
         }
      }
   }
   // ==================================================
   // CLOSE_POSITION
   // ==================================================
   else if(action == "CLOSE_POSITION")
   {
      double volume_before = PositionGetDouble(POSITION_VOLUME);
      bool sent = trade.PositionClose(ticket);
      retcode   = (int)trade.ResultRetcode();

      if(sent && retcode == TRADE_RETCODE_DONE)
      {
         status = "executed";
         executed_vol = trade.ResultVolume();
         if(executed_vol <= 0) executed_vol = volume_before;
         g_diag_mgmt_executed++;
      }
      else if(retcode == TRADE_RETCODE_DONE_PARTIAL)
      {
         status = "partial";
         executed_vol = trade.ResultVolume();
         if(executed_vol <= 0)
         {
            double remaining = 0.0;
            if(PositionSelectByTicket(ticket))
               remaining = PositionGetDouble(POSITION_VOLUME);
            executed_vol = MathMax(0.0, volume_before - remaining);
         }
         error_msg = "CLOSE_PARTIALLY_FILLED";
         g_diag_mgmt_executed++;
      }
      else
      {
         error_msg = StringFormat("CLOSE_FAILED_retcode=%d", retcode);
      }
   }
   // ==================================================
   // PARTIAL_CLOSE
   // ==================================================
   else if(action == "PARTIAL_CLOSE")
   {
      if(close_volume <= 0)
      {
         error_msg = "INVALID_CLOSE_VOLUME";
      }
      else
      {
         double current_vol = PositionGetDouble(POSITION_VOLUME);

         // تحقق من مواصفات الحجم
         string vol_reason;
         if(!ValidateVolume(symbol, close_volume, vol_reason))
         {
            error_msg = "INVALID_VOLUME:" + vol_reason;
         }
         else if(close_volume >= current_vol - 1e-9)
         {
            // إغلاق كامل
            bool sent = trade.PositionClose(ticket);
            retcode   = (int)trade.ResultRetcode();
            if(sent && retcode == TRADE_RETCODE_DONE)
            {
               status = "executed";
               executed_vol = current_vol;
               g_diag_mgmt_executed++;
            }
            else
               error_msg = StringFormat("CLOSE_FAILED_retcode=%d", retcode);
         }
         else
         {
            bool sent = trade.PositionClosePartial(ticket, close_volume);
            retcode   = (int)trade.ResultRetcode();
            if(sent && retcode == TRADE_RETCODE_DONE)
            {
               status = "executed";
               executed_vol = trade.ResultVolume();
               if(executed_vol <= 0) executed_vol = close_volume;
               g_diag_mgmt_executed++;
            }
            else if(retcode == TRADE_RETCODE_DONE_PARTIAL)
            {
               status = "partial";
               executed_vol = trade.ResultVolume();
               if(executed_vol <= 0)
               {
                  double remaining = 0.0;
                  if(PositionSelectByTicket(ticket))
                     remaining = PositionGetDouble(POSITION_VOLUME);
                  executed_vol = MathMax(0.0, current_vol - remaining);
               }
               error_msg = "PARTIAL_CLOSE_PARTIALLY_FILLED";
               g_diag_mgmt_executed++;
            }
            else
               error_msg = StringFormat("PARTIAL_CLOSE_FAILED_retcode=%d", retcode);
         }
      }
   }
   // ==================================================
   // UNKNOWN
   // ==================================================
   else
   {
      error_msg = "UNSUPPORTED_ACTION:" + action;
   }

   if(status != "executed") g_diag_mgmt_failed++;

   ReleaseManagementMutex(identifier);

   // إرسال التقرير
   ReportPositionCommand(command_id, status, ticket, retcode,
                         error_msg, executed_sl, executed_tp,
                         executed_vol);
}

//====================================================================
// SYNC: CANDLES
//====================================================================
int InitialCandleCount(ENUM_TIMEFRAMES timeframe)
{
   if(timeframe == DirectionTimeframe)    return MathMax(60, DirectionCandlesInitial);
   if(timeframe == ConfirmationTimeframe) return MathMax(60, ConfirmationCandlesInitial);
   if(timeframe == EntryTimeframe)        return MathMax(60, EntryCandlesInitial);
   return 60;
}

datetime BackendLastCandleTime(string symbol, ENUM_TIMEFRAMES timeframe)
{
   string response;
   string path = "/api/v1/mt5/candles/status?symbol=" + Canonical(symbol) +
                 "&timeframe=" + TimeframeName(timeframe) +
                 "&feed_key=" + UrlEncodeQuery(BrokerFeedKey());
   if(BrokerServerTimeZone != "")
      path += "&server_timezone=" + UrlEncodeQuery(BrokerServerTimeZone);
   if(!Http("GET", path, "", response))
      return 0;

   if(BrokerServerTimeZone != "")
   {
      string last_server = JStr(response, "last_open_time_server");
      if(last_server == "") return 0;
      return ParseBrokerLocalIsoTime(last_server);
   }

   string last = JStr(response, "last_open_time");
   if(last == "") return 0;
   return ParseIsoTime(last);
}

// ✅ محدث: يرسل is_closed
string BuildCandleArray(string symbol, ENUM_TIMEFRAMES timeframe,
                        datetime last_backend_time, int max_count)
{
   MqlRates rates[];
   ArraySetAsSeries(rates, true);

   int count_request = 0, start_pos = 0;
   if(last_backend_time <= 0)
   {
      count_request = MathMin(InitialCandleCount(timeframe), max_count);
      start_pos     = 0;
   }
   else
   {
      int shift = iBarShift(symbol, timeframe, last_backend_time, false);
      // Never turn an invalid/future watermark into shift=0: that would
      // silently sync only the currently forming candle.
      if(shift < 0) return "";
      // last_backend_time is the latest CLOSED candle. Include every bar
      // newer than that watermark as well: in particular, the bar at
      // shift-1 may have been sent as is_closed=false on the previous sync
      // and must be resent now as is_closed=true after it closes.
      // shift+1 deliberately includes positions 0..shift (forming bar,
      // newly closed bars, and the watermark candle) in series indexing.
      count_request = MathMin(shift + 1, max_count);
      start_pos     = MathMax(0, (shift + 1) - count_request);
   }

   if(count_request <= 0) return "";
   int copied = CopyRates(symbol, timeframe, start_pos, count_request, rates);
   if(copied != count_request || ArraySize(rates) != count_request)
      return "";

   // A backend watermark later than the newest broker bar indicates a
   // timezone/clock contract error. Do not send a misleading one-bar batch.
   if(last_backend_time > 0 && rates[0].time < last_backend_time)
      return "";

   int    digits    = (int)SymbolInfoInteger(symbol, SYMBOL_DIGITS);
   string tf        = TimeframeName(timeframe);
   string canonical = Canonical(symbol);
   string array     = "";

   // rates[0] هي الأحدث (ArraySetAsSeries=true)
   // نرسل من الأقدم للأحدث
   for(int i = ArraySize(rates) - 1; i >= 0; i--)
   {
      // الشمعة الأحدث (i==0) قيد التكوين حالياً
      bool is_closed = (i != 0);

      string item = StringFormat(
         "{\"symbol\":\"%s\",\"timeframe\":\"%s\",\"open_time\":\"%s\","
         "\"open\":%s,\"high\":%s,\"low\":%s,\"close\":%s,\"volume\":%I64d,"
         "\"is_closed\":%s}",
         EscapeJson(canonical), EscapeJson(tf), CandleTimestamp(rates[i].time),
         DoubleToString(rates[i].open,  digits),
         DoubleToString(rates[i].high,  digits),
         DoubleToString(rates[i].low,   digits),
         DoubleToString(rates[i].close, digits),
         (long)rates[i].tick_volume,
         is_closed ? "true" : "false"
      );
      if(array != "") array += ",";
      array += item;
   }
   return array;
}

bool SyncTimeframe(string symbol, ENUM_TIMEFRAMES timeframe)
{
   int rounds = 0;
   while(rounds < CandleRecoveryRoundsPerSync)
   {
      datetime last_backend_time = BackendLastCandleTime(symbol, timeframe);
      string candles = BuildCandleArray(symbol, timeframe, last_backend_time,
                                        MathMax(1, CandleRecoveryBatch));
      if(candles == "")
      {
         LogWarn(StringFormat("CANDLE_SYNC_NO_DATA_OR_INVALID_WATERMARK %s %s last=%s",
                              Canonical(symbol), TimeframeName(timeframe),
                              last_backend_time > 0 ? CandleTimestamp(last_backend_time) : "none"));
         return false;
      }

      string body = StringFormat(
         "{\"account_number\":%I64d,\"broker\":\"%s\",\"server\":\"%s\","
         "\"symbol\":\"%s\",\"timeframe\":\"%s\",\"server_timezone\":\"%s\","
         "\"candles\":[%s],\"ea_id\":\"%s\"}",
         (long)AccountInfoInteger(ACCOUNT_LOGIN),EscapeJson(AccountInfoString(ACCOUNT_COMPANY)),
         EscapeJson(AccountInfoString(ACCOUNT_SERVER)),EscapeJson(Canonical(symbol)),
         EscapeJson(TimeframeName(timeframe)),EscapeJson(BrokerServerTimeZone),candles,EscapeJson(EAId)
      );

      string out;
      if(!Http("POST", "/api/v1/mt5/candles/sync", body, out)) return false;
      if(BackendLastCandleTime(symbol, timeframe) <= last_backend_time) break;
      rounds++;
   }

   datetime expected_latest = iTime(symbol, timeframe, 1);
   datetime persisted_latest = BackendLastCandleTime(symbol, timeframe);
   if(expected_latest <= 0 || persisted_latest < expected_latest)
   {
      LogWarn(StringFormat("CANDLE_SYNC_WATERMARK_INCOMPLETE %s %s expected=%s persisted=%s",
                           Canonical(symbol), TimeframeName(timeframe),
                           CandleTimestamp(expected_latest),
                           persisted_latest > 0 ? CandleTimestamp(persisted_latest) : "none"));
      return false;
   }
   return true;
}

// ✅ محدث: يرسل freeze_level_points
bool SyncSymbol(string symbol)
{
   // A disabled optional market must not block synchronization of enabled symbols.
   if(!IsConfiguredSymbolEnabled(Canonical(symbol))) return true;
   if(!SymbolSelect(symbol, true)) return false;

   int digits=(int)SymbolInfoInteger(symbol,SYMBOL_DIGITS);
   double point=SymbolInfoDouble(symbol,SYMBOL_POINT);
   double tick_size=SymbolInfoDouble(symbol,SYMBOL_TRADE_TICK_SIZE);
   double tick_value=SymbolInfoDouble(symbol,SYMBOL_TRADE_TICK_VALUE);
   double tick_value_loss=SymbolInfoDouble(symbol,SYMBOL_TRADE_TICK_VALUE_LOSS);
   double tick_value_profit=SymbolInfoDouble(symbol,SYMBOL_TRADE_TICK_VALUE_PROFIT);
   double vmin=SymbolInfoDouble(symbol,SYMBOL_VOLUME_MIN);
   double vmax=SymbolInfoDouble(symbol,SYMBOL_VOLUME_MAX);
   double vstep=SymbolInfoDouble(symbol,SYMBOL_VOLUME_STEP);
   int stops=(int)SymbolInfoInteger(symbol,SYMBOL_TRADE_STOPS_LEVEL);
   int freeze=(int)SymbolInfoInteger(symbol,SYMBOL_TRADE_FREEZE_LEVEL);
   int spread_points=(int)SymbolInfoInteger(symbol,SYMBOL_SPREAD);
   int calculation_mode=(int)SymbolInfoInteger(symbol,SYMBOL_TRADE_CALC_MODE);
   double contract=SymbolInfoDouble(symbol,SYMBOL_TRADE_CONTRACT_SIZE);
   double swap_long=0.0, swap_short=0.0;
   bool swap_long_known=SymbolInfoDouble(symbol,SYMBOL_SWAP_LONG,swap_long);
   bool swap_short_known=SymbolInfoDouble(symbol,SYMBOL_SWAP_SHORT,swap_short);
   long swap_mode_value=0, swap_rollover_value=0;
   bool swap_mode_known=SymbolInfoInteger(symbol,SYMBOL_SWAP_MODE,swap_mode_value);
   bool swap_rollover_known=SymbolInfoInteger(symbol,SYMBOL_SWAP_ROLLOVER3DAYS,swap_rollover_value);
   int swap_mode=(int)swap_mode_value;
   int swap_rollover3days=(int)swap_rollover_value;
   bool swap_known=swap_long_known && swap_short_known && swap_mode_known && swap_rollover_known;
   double margin_buy=0.0, margin_sell=0.0;
   bool margin_buy_known=false, margin_sell_known=false;
   MqlTick margin_tick;
   if(SymbolInfoTick(symbol,margin_tick))
   {
      margin_buy_known=OrderCalcMargin(ORDER_TYPE_BUY,symbol,1.0,margin_tick.ask,margin_buy);
      margin_sell_known=OrderCalcMargin(ORDER_TYPE_SELL,symbol,1.0,margin_tick.bid,margin_sell);
   }
   bool margin_known=margin_buy_known && margin_sell_known && margin_buy>0.0 && margin_sell>0.0;
   double margin_per_lot=margin_known ? MathMax(margin_buy,margin_sell) : 0.0;
   string account_currency=AccountInfoString(ACCOUNT_CURRENCY);
   string profit_currency=SymbolInfoString(symbol,SYMBOL_CURRENCY_PROFIT);
   string margin_currency=SymbolInfoString(symbol,SYMBOL_CURRENCY_MARGIN);

   if(point<=0 || tick_size<=0 || tick_value<=0 || tick_value_loss<=0 ||
      tick_value_profit<=0 || vmin<=0 || vmax<=0 || vstep<=0 || contract<=0 ||
      account_currency=="") return false;

   string exact_symbol=Canonical(symbol);
   string body=StringFormat(
      "{\"account_number\":%I64d,\"broker\":\"%s\",\"server\":\"%s\","
      "\"symbol\":\"%s\",\"base_symbol\":\"%s\",\"digits\":%d,"
      "\"point\":%.12f,\"tick_size\":%.12f,\"tick_value\":%.12f,"
      "\"tick_value_loss\":%.12f,\"tick_value_profit\":%.12f,"
      "\"account_currency\":\"%s\",\"profit_currency\":\"%s\","
      "\"margin_currency\":\"%s\",\"calculation_mode\":%d,\"spread_points\":%d,"
      "\"volume_min\":%.8f,\"volume_max\":%.8f,\"volume_step\":%.8f,"
      "\"stops_level_points\":%d,\"freeze_level_points\":%d,"
      "\"contract_size\":%.8f,\"swap_long\":%.8f,\"swap_short\":%.8f,\"swap_known\":%s,"
      "\"swap_mode\":%d,\"swap_rollover3days\":%d,\"server_timezone\":\"%s\","
      "\"margin_per_lot\":%.8f,\"margin_known\":%s,"
      "\"commission_per_lot\":0.0,\"commission_known\":false,"
      "\"commission_source\":\"UNAVAILABLE_FROM_SYMBOL_INFO\"}",
      (long)AccountInfoInteger(ACCOUNT_LOGIN),
      EscapeJson(AccountInfoString(ACCOUNT_COMPANY)),
      EscapeJson(AccountInfoString(ACCOUNT_SERVER)),
      EscapeJson(exact_symbol),EscapeJson(exact_symbol),digits,point,tick_size,tick_value,
      tick_value_loss,tick_value_profit,EscapeJson(account_currency),
      EscapeJson(profit_currency),EscapeJson(margin_currency),calculation_mode,spread_points,
      vmin,vmax,vstep,stops,freeze,contract,swap_long,swap_short,
      swap_known ? "true" : "false",swap_mode,swap_rollover3days,
      EscapeJson(BrokerServerTimeZone),margin_per_lot,margin_known ? "true" : "false"
   );

   string out;
   if(!Http("POST","/api/v1/mt5/specs/sync",body,out)) return false;

   ENUM_TIMEFRAMES timeframes[3]={DirectionTimeframe,ConfirmationTimeframe,EntryTimeframe};
   for(int t=0;t<3;t++)
   {
      bool already=false;
      for(int p=0;p<t;p++) if(timeframes[p]==timeframes[t]) { already=true; break; }
      if(already) continue;
      if(!SyncTimeframe(symbol,timeframes[t])) return false;
      int symbol_slot = (Canonical(symbol)=="EURUSD") ? 0 :
                        (Canonical(symbol)=="GBPUSD") ? 1 : 2;
      int timeframe_slot = (timeframes[t]==DirectionTimeframe) ? 0 :
                           (timeframes[t]==ConfirmationTimeframe) ? 1 : 2;
      datetime latest_closed = iTime(symbol,timeframes[t],1);
      if(latest_closed > 0) g_last_closed_sync[symbol_slot][timeframe_slot] = latest_closed;
   }
   return true;
}

// Live candle path: send one new closed bar only; never poll the backend watermark.
bool SyncOneClosedCandle(string symbol, ENUM_TIMEFRAMES timeframe)
{
   int symbol_slot = (Canonical(symbol)=="EURUSD") ? 0 :
                     (Canonical(symbol)=="GBPUSD") ? 1 : 2;
   int timeframe_slot = (timeframe==DirectionTimeframe) ? 0 :
                        (timeframe==ConfirmationTimeframe) ? 1 : 2;
   datetime latest_closed = iTime(symbol,timeframe,1);
   if(latest_closed <= 0) return false;
   if(latest_closed <= g_last_closed_sync[symbol_slot][timeframe_slot]) return true;
   datetime now=TimeCurrent();
   if(now-g_last_candle_attempt[symbol_slot][timeframe_slot] < 10) return true;
   g_last_candle_attempt[symbol_slot][timeframe_slot]=now;

   MqlRates rates[];
   ArraySetAsSeries(rates,true);
   if(CopyRates(symbol,timeframe,1,1,rates)!=1 || ArraySize(rates)!=1) return false;

   int digits=(int)SymbolInfoInteger(symbol,SYMBOL_DIGITS);
   string item=StringFormat(
      "{\"symbol\":\"%s\",\"timeframe\":\"%s\",\"open_time\":\"%s\","
      "\"open\":%s,\"high\":%s,\"low\":%s,\"close\":%s,\"volume\":%I64d,\"is_closed\":true}",
      EscapeJson(Canonical(symbol)),EscapeJson(TimeframeName(timeframe)),CandleTimestamp(rates[0].time),
      DoubleToString(rates[0].open,digits),DoubleToString(rates[0].high,digits),
      DoubleToString(rates[0].low,digits),DoubleToString(rates[0].close,digits),
      (long)rates[0].tick_volume
   );
   string body=StringFormat(
      "{\"account_number\":%I64d,\"broker\":\"%s\",\"server\":\"%s\","
      "\"symbol\":\"%s\",\"timeframe\":\"%s\",\"server_timezone\":\"%s\","
      "\"candles\":[%s],\"ea_id\":\"%s\"}",
      (long)AccountInfoInteger(ACCOUNT_LOGIN),EscapeJson(AccountInfoString(ACCOUNT_COMPANY)),
      EscapeJson(AccountInfoString(ACCOUNT_SERVER)),EscapeJson(Canonical(symbol)),
      EscapeJson(TimeframeName(timeframe)),EscapeJson(BrokerServerTimeZone),item,EscapeJson(EAId)
   );
   string out;
   if(!Http("POST","/api/v1/mt5/candles/sync",body,out)) return false;
   datetime persisted_time=BackendLastCandleTime(symbol,timeframe);
   if(persisted_time < rates[0].time) return false;
   g_last_closed_sync[symbol_slot][timeframe_slot]=rates[0].time;
   return true;
}

void SyncNewClosedCandles()
{
   string symbols[3];
   int count=0;
   if(IsConfiguredSymbolEnabled("EURUSD")) symbols[count++]=SymbolEUR;
   if(IsConfiguredSymbolEnabled("GBPUSD")) symbols[count++]=SymbolGBP;
   if(IsConfiguredSymbolEnabled("XAUUSD")) symbols[count++]=SymbolXAU;
   ENUM_TIMEFRAMES tfs[3]={DirectionTimeframe,ConfirmationTimeframe,EntryTimeframe};
   for(int s=0;s<count;s++)
   {
      if(!SymbolSelect(symbols[s],true)) continue;
      for(int t=0;t<3;t++)
      {
         bool duplicate=false;
         for(int p=0;p<t;p++) if(tfs[p]==tfs[t]) { duplicate=true; break; }
         if(duplicate) continue;
         if(!SyncOneClosedCandle(symbols[s],tfs[t]))
            LogWarn(StringFormat("Incremental candle sync failed: %s %s",Canonical(symbols[s]),TimeframeName(tfs[t])));
      }
   }
}

//====================================================================
// SYNC: POSITIONS / PENDING / HISTORY / HEARTBEAT
//====================================================================

// ✅ محدث: يرسل identifier, magic, current_price, open_time
bool SyncPositions()
{
   long login = (long)AccountInfoInteger(ACCOUNT_LOGIN);
   string positions = "";

   for(int i = 0; i < PositionsTotal(); i++)
   {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0) continue;
      if(SyncScope == EA_POSITIONS_ONLY && PositionGetInteger(POSITION_MAGIC) != Magic) continue;

      string symbol = Canonical(PositionGetString(POSITION_SYMBOL));
      string side   = (PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY) ? "BUY" : "SELL";

      ulong    identifier   = (ulong)PositionGetInteger(POSITION_IDENTIFIER);
      long     pos_magic    = PositionGetInteger(POSITION_MAGIC);
      double   current_p    = PositionGetDouble(POSITION_PRICE_CURRENT);
      datetime open_time    = (datetime)PositionGetInteger(POSITION_TIME);
      datetime update_time  = (datetime)PositionGetInteger(POSITION_TIME_UPDATE);

      string item = StringFormat(
         "{\"ticket\":%I64d,\"identifier\":%I64d,\"magic\":%I64d,"
         "\"symbol\":\"%s\",\"side\":\"%s\",\"volume\":%.8f,"
         "\"price_open\":%.10f,\"current_price\":%.10f,"
         "\"stop_loss\":%.10f,\"take_profit\":%.10f,"
         "\"profit\":%.4f,\"open_time\":\"%s\",\"updated_at\":\"%s\"}",
         (long)ticket,
         (long)identifier,
         pos_magic,
         EscapeJson(symbol), side,
         PositionGetDouble(POSITION_VOLUME),
         PositionGetDouble(POSITION_PRICE_OPEN),
         current_p,
         PositionGetDouble(POSITION_SL),
         PositionGetDouble(POSITION_TP),
         PositionGetDouble(POSITION_PROFIT),
         IsoTime(open_time),
         IsoTime(update_time)
      );
      if(positions != "") positions += ",";
      positions += item;
   }

   string out;
   string sync_scope = (SyncScope == EA_POSITIONS_ONLY) ? "EA_POSITIONS_ONLY" : "ALL_ACCOUNT_POSITIONS";
   string body = StringFormat(
      "{\"account_number\":%I64d,\"broker\":\"%s\",\"server\":\"%s\",\"ea_id\":\"%s\",\"magic\":%I64d,\"sync_scope\":\"%s\",\"positions\":[%s]}",
      login, EscapeJson(AccountInfoString(ACCOUNT_COMPANY)), EscapeJson(AccountInfoString(ACCOUNT_SERVER)), EscapeJson(EAId), Magic, sync_scope, positions
   );

   g_diag_synced = 0;
   bool ok = Http("POST", "/api/v1/mt5/positions/sync", body, out);
   if(ok) g_diag_synced = 1;
   return ok;
}

bool SyncPendingOrders()
{
   long login = (long)AccountInfoInteger(ACCOUNT_LOGIN);
   string orders = "";

   for(int i = 0; i < OrdersTotal(); i++)
   {
      ulong ticket = OrderGetTicket(i);
      if(ticket == 0) continue;
      if(SyncScope == EA_POSITIONS_ONLY && OrderGetInteger(ORDER_MAGIC) != Magic) continue;

      ENUM_ORDER_TYPE type = (ENUM_ORDER_TYPE)OrderGetInteger(ORDER_TYPE);
      string side = "";
      if(type == ORDER_TYPE_BUY_LIMIT)       side = "BUY_LIMIT";
      else if(type == ORDER_TYPE_SELL_LIMIT) side = "SELL_LIMIT";
      else if(type == ORDER_TYPE_BUY_STOP)   side = "BUY_STOP";
      else if(type == ORDER_TYPE_SELL_STOP)  side = "SELL_STOP";
      else continue;

      long order_magic = OrderGetInteger(ORDER_MAGIC);
      string item = StringFormat(
         "{\"ticket\":%I64d,\"magic\":%I64d,\"symbol\":\"%s\",\"side\":\"%s\",\"volume\":%.8f,"
         "\"price_open\":%.10f,\"stop_loss\":%.10f,\"take_profit\":%.10f,"
         "\"updated_at\":\"%s\"}",
         (long)ticket, order_magic, EscapeJson(Canonical(OrderGetString(ORDER_SYMBOL))), side,
         OrderGetDouble(ORDER_VOLUME_CURRENT),
         OrderGetDouble(ORDER_PRICE_OPEN),
         OrderGetDouble(ORDER_SL),
         OrderGetDouble(ORDER_TP),
         IsoTime((datetime)OrderGetInteger(ORDER_TIME_SETUP))
      );
      if(orders != "") orders += ",";
      orders += item;
   }

   string out;
   string sync_scope = (SyncScope == EA_POSITIONS_ONLY) ? "EA_POSITIONS_ONLY" : "ALL_ACCOUNT_POSITIONS";
   string body = StringFormat(
      "{\"account_number\":%I64d,\"broker\":\"%s\",\"server\":\"%s\",\"ea_id\":\"%s\",\"magic\":%I64d,\"sync_scope\":\"%s\",\"orders\":[%s]}",
      login, EscapeJson(AccountInfoString(ACCOUNT_COMPANY)), EscapeJson(AccountInfoString(ACCOUNT_SERVER)), EscapeJson(EAId), Magic, sync_scope, orders
   );

   return Http("POST", "/api/v1/mt5/pending-orders/sync", body, out);
}

bool BuildOpenPriceCache(PositionOpenInfo &cache[])
{
   ArrayResize(cache, 0);
   int total = HistoryDealsTotal();

   // Keep all entry events in chronological order. This preserves old
   // entries outside the last-30-day closing-deal window.
   for(int i = 0; i < total; i++)
   {
      ulong t = HistoryDealGetTicket(i);
      if(t == 0) continue;

      long entry = HistoryDealGetInteger(t, DEAL_ENTRY);
      if(entry != DEAL_ENTRY_IN && entry != DEAL_ENTRY_INOUT) continue;

      ulong pos_id = (ulong)HistoryDealGetInteger(t, DEAL_POSITION_ID);
      if(pos_id == 0) continue;

      long deal_type = HistoryDealGetInteger(t, DEAL_TYPE);
      if(deal_type != DEAL_TYPE_BUY && deal_type != DEAL_TYPE_SELL) continue;

      int size = ArraySize(cache);
      ArrayResize(cache, size + 1);
      cache[size].position_id   = pos_id;
      cache[size].deal_ticket   = t;
      cache[size].open_price    = HistoryDealGetDouble(t, DEAL_PRICE);
      cache[size].volume        = HistoryDealGetDouble(t, DEAL_VOLUME);
      cache[size].commission    = HistoryDealGetDouble(t, DEAL_COMMISSION);
      cache[size].open_time     = HistoryDealGetInteger(t, DEAL_TIME);
      cache[size].position_type = deal_type;
      cache[size].is_reversal   = (entry == DEAL_ENTRY_INOUT);
   }
   return true;
}

bool FindOpenPrice(PositionOpenInfo &cache[], ulong position_id,
                   ulong closing_deal_ticket,
                   double &out_price, long &out_time, long &out_type,
                   double &out_entry_commission, double &out_entry_volume,
                   bool &out_commission_complete)
{
   double weighted_price = 0.0;
   double total_volume = 0.0;
   out_entry_commission = 0.0;
   out_entry_volume = 0.0;
   out_commission_complete = true;
   bool found = false;

   // Walk backwards. The most recent INOUT starts a new netting position.
   for(int i = ArraySize(cache) - 1; i >= 0; i--)
   {
      if(cache[i].position_id != position_id) continue;
      // Do not use the INOUT closing deal itself as the new position entry.
      if(cache[i].deal_ticket >= closing_deal_ticket) continue;

      if(!found)
      {
         out_type = cache[i].position_type;
         found = true;
      }
      else if(cache[i].position_type != out_type)
      {
         break;
      }

      weighted_price += cache[i].open_price * cache[i].volume;
      total_volume += cache[i].volume;
      out_entry_commission += cache[i].commission;
      out_entry_volume += cache[i].volume;
      out_time = cache[i].open_time;

      // An INOUT reversal combines close/open charges in one deal. Do not
      // certify round-turn commission when that allocation is ambiguous.
      if(cache[i].is_reversal)
      {
         out_commission_complete = false;
         break;
      }
   }

   if(!found || total_volume <= 0.0) return false;
   out_price = weighted_price / total_volume;
   return true;
}

bool SyncHistoryDeals()
{
   // Select full history so opening deals older than 30 days are available
   // when rebuilding entry price/time for previously closed trades.
   datetime to = TimeCurrent() + 60;
   if(!HistorySelect(0, to)) return false;

   PositionOpenInfo cache[];
   BuildOpenPriceCache(cache);

   long login = (long)AccountInfoInteger(ACCOUNT_LOGIN);
   int total_deals = HistoryDealsTotal();
   string deals_json = "";
   int count = 0;
   int missing_open_info = 0;

   for(int i = total_deals - 1; i >= 0; i--)
   {
      ulong deal_ticket = HistoryDealGetTicket(i);
      if(deal_ticket == 0) continue;

      long entry_type = HistoryDealGetInteger(deal_ticket, DEAL_ENTRY);
      if(entry_type != DEAL_ENTRY_OUT && entry_type != DEAL_ENTRY_INOUT) continue;

      ulong  order_ticket    = (ulong)HistoryDealGetInteger(deal_ticket, DEAL_ORDER);
      ulong  position_ticket = (ulong)HistoryDealGetInteger(deal_ticket, DEAL_POSITION_ID);
      string sym             = Canonical(HistoryDealGetString(deal_ticket, DEAL_SYMBOL));
      long   type            = HistoryDealGetInteger(deal_ticket, DEAL_TYPE);

      // DEAL_TYPE is the direction of the closing transaction; the closed
      // position had the opposite direction unless its entry deal is found.
      string side = (type == DEAL_TYPE_BUY) ? "SELL" : "BUY";

      double vol         = HistoryDealGetDouble(deal_ticket, DEAL_VOLUME);
      double close_price = HistoryDealGetDouble(deal_ticket, DEAL_PRICE);
      double profit      = HistoryDealGetDouble(deal_ticket, DEAL_PROFIT);
      double comm        = HistoryDealGetDouble(deal_ticket, DEAL_COMMISSION);
      double swap        = HistoryDealGetDouble(deal_ticket, DEAL_SWAP);
      string comment     = HistoryDealGetString(deal_ticket, DEAL_COMMENT);
      long   close_time  = HistoryDealGetInteger(deal_ticket, DEAL_TIME);
      long   deal_magic  = HistoryDealGetInteger(deal_ticket, DEAL_MAGIC);

      double open_price = close_price;
      long   open_time  = close_time;
      double cached_price;
      long cached_time;
      long cached_type;
      double entry_commission = 0.0;
      double entry_volume = 0.0;
      bool entry_commission_complete = false;
      bool has_open_info = FindOpenPrice(
         cache, position_ticket, deal_ticket, cached_price, cached_time, cached_type,
         entry_commission, entry_volume, entry_commission_complete
      );
      if(has_open_info)
      {
         open_price = cached_price;
         open_time  = cached_time;
         side = (cached_type == DEAL_TYPE_BUY) ? "BUY" : "SELL";
      }
      else
      {
         missing_open_info++;
      }

      // Allocate entry-side commission proportionally across closed volume.
      // A closing record is complete only when matching entry history exists
      // and no INOUT reversal made the commission split ambiguous.
      bool commission_complete = (entry_type == DEAL_ENTRY_OUT && has_open_info &&
                                  entry_commission_complete && entry_volume > 0.0 &&
                                  entry_volume + 0.00000001 >= vol);
      double round_turn_commission = comm;
      if(commission_complete)
         round_turn_commission += entry_commission * (vol / entry_volume);

      string item = StringFormat(
         "{\"deal_ticket\":%I64d,\"order_ticket\":%I64d,\"position_ticket\":%I64d,\"magic\":%I64d,"
         "\"symbol\":\"%s\",\"side\":\"%s\",\"volume\":%s,\"open_price\":%s,"
         "\"close_price\":%s,\"sl\":0.0,\"tp\":0.0,\"profit\":%s,"
         "\"commission\":%s,\"commission_complete\":%s,\"swap\":%s,\"comment\":\"%s\","
         "\"open_time\":%I64d,\"close_time\":%I64d}",
         (long)deal_ticket, (long)order_ticket, (long)position_ticket, deal_magic,
         EscapeJson(sym), side,
         DoubleToString(vol, 4), DoubleToString(open_price, 5),
         DoubleToString(close_price, 5),
         DoubleToString(profit, 4), DoubleToString(round_turn_commission, 8),
         commission_complete ? "true" : "false", DoubleToString(swap, 4),
         EscapeJson(comment), open_time, close_time
      );

      if(deals_json != "") deals_json += ",";
      deals_json += item;
      count++;
      if(count >= 200) break;
   }

   if(deals_json == "") return true;

   if(missing_open_info > 0)
      PrintFormat("History sync: %d closing deals have no matching entry deal; entry price/time are estimates.",
                  missing_open_info);

   string body = StringFormat(
      "{\"account_number\":%I64d,\"broker\":\"%s\",\"server\":\"%s\","
      "\"ea_id\":\"%s\",\"magic\":%I64d,\"deals\":[%s]}",
      login,EscapeJson(AccountInfoString(ACCOUNT_COMPANY)),EscapeJson(AccountInfoString(ACCOUNT_SERVER)),
      EscapeJson(EAId),Magic,deals_json
   );

   string out;
   return Http("POST", "/api/v1/mt5/history/sync", body, out);
}

bool SyncHeartbeatAndAccount()
{
   long   login   = (long)AccountInfoInteger(ACCOUNT_LOGIN);
   double balance = AccountInfoDouble(ACCOUNT_BALANCE);
   double equity  = AccountInfoDouble(ACCOUNT_EQUITY);
   double margin  = AccountInfoDouble(ACCOUNT_MARGIN);
   bool   is_trade_allowed = TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) != 0;
   string trade_str = is_trade_allowed ? "true" : "false";

   string body = StringFormat(
      "{\"account_number\":%I64d,\"balance\":%.4f,\"equity\":%.4f,"
      "\"margin\":%.4f,\"free_margin\":%.4f,\"profit\":%.4f,"
      "\"is_connected\":true,\"margin_level\":%.4f,\"server\":\"%s\",\"broker\":\"%s\","
      "\"currency\":\"%s\",\"leverage\":%d,\"is_trade_allowed\":%s,"
      "\"ea_id\":\"%s\",\"ea_version\":\"15.5\"}",
      login, balance, equity, margin,
      AccountInfoDouble(ACCOUNT_MARGIN_FREE), equity - balance,
      margin > 0 ? equity / margin * 100.0 : 0.0,
      EscapeJson(AccountInfoString(ACCOUNT_SERVER)),
      EscapeJson(AccountInfoString(ACCOUNT_COMPANY)),
      EscapeJson(AccountInfoString(ACCOUNT_CURRENCY)),
      (int)AccountInfoInteger(ACCOUNT_LEVERAGE), trade_str, EscapeJson(EAId)
   );

   string out;
   bool ok1 = Http("POST", "/api/v1/mt5/account/sync", body, out);
   bool ok2 = Http("POST", "/api/v1/mt5/heartbeat",    body, out);
   // Both endpoints must confirm; partial success must not mark the EA ready.
   return ok1 && ok2;
}

bool SyncMarketQuotes()
{
   string quotes = "";
   string symbols[3];
   int symbol_count = 0;
   if(IsConfiguredSymbolEnabled("EURUSD")) symbols[symbol_count++] = SymbolEUR;
   if(IsConfiguredSymbolEnabled("GBPUSD")) symbols[symbol_count++] = SymbolGBP;
   if(IsConfiguredSymbolEnabled("XAUUSD")) symbols[symbol_count++] = SymbolXAU;

   long login = (long)AccountInfoInteger(ACCOUNT_LOGIN);
   string broker = EscapeJson(AccountInfoString(ACCOUNT_COMPANY));
   string server = EscapeJson(AccountInfoString(ACCOUNT_SERVER));
   string ea_id = EscapeJson(EAId);

   for(int i = 0; i < symbol_count; i++)
   {
      string broker_symbol = symbols[i];
      if(broker_symbol == "") continue;
      string canonical = Canonical(broker_symbol);

      bool duplicate = false;
      for(int j = 0; j < i; j++)
         if(Canonical(symbols[j]) == canonical) { duplicate = true; break; }
      if(duplicate) continue;

      if(!SymbolSelect(broker_symbol, true)) continue;
      MqlTick tick;
      if(!SymbolInfoTick(broker_symbol, tick)) continue;
      if(tick.bid <= 0 || tick.ask < tick.bid || tick.time <= 0) continue;

      string item = StringFormat(
         "{\"account_number\":%I64d,\"broker\":\"%s\",\"server\":\"%s\","
         "\"ea_id\":\"%s\",\"symbol\":\"%s\","
         "\"bid\":%.10f,\"ask\":%.10f,\"quote_time\":\"%s\"}",
         login, broker, server, ea_id, EscapeJson(canonical),
         tick.bid, tick.ask, IsoTime(tick.time)
      );
      if(quotes != "") quotes += ",";
      quotes += item;
   }

   if(quotes == "") return false;
   string body = StringFormat("{\"quotes\":[%s]}", quotes);
   string out;
   return HttpWithRetry("POST", "/api/v1/mt5/quotes/sync", body, out, 1);
}

bool PerformInitialSync()
{
   bool critical_failed = false;

   if(!SyncHeartbeatAndAccount()) { LogError("Initial Sync: Account/Heartbeat failed"); critical_failed = true; }
   if(!SyncPositions())           { LogError("Initial Sync: SyncPositions failed");     critical_failed = true; }
   if(!SyncPendingOrders())       { LogError("Initial Sync: SyncPendingOrders failed"); critical_failed = true; }
   if(!IsConfiguredSymbolEnabled("EURUSD") && !IsConfiguredSymbolEnabled("GBPUSD") &&
      !IsConfiguredSymbolEnabled("XAUUSD"))
   { LogError("Initial Sync: no trading symbols enabled"); critical_failed = true; }
   if(IsConfiguredSymbolEnabled("EURUSD") && !SyncSymbol(SymbolEUR))
   { LogError("Initial Sync: SyncSymbol(EURUSD) failed"); critical_failed = true; }
   if(IsConfiguredSymbolEnabled("XAUUSD") && !SyncSymbol(SymbolXAU))
   { LogError("Initial Sync: SyncSymbol(XAUUSD) failed"); critical_failed = true; }
   if(IsConfiguredSymbolEnabled("GBPUSD") && !SyncSymbol(SymbolGBP))
   { LogError("Initial Sync: SyncSymbol(GBPUSD) failed"); critical_failed = true; }
   // Require a fresh broker quote snapshot before enabling backend command polling.
   if(!SyncMarketQuotes())
   { LogError("Initial Sync: live BID/ASK quote synchronization failed"); critical_failed = true; }

   if(critical_failed) { LogError("Initial Sync FAILED — backend NOT ready"); return false; }
   LogInfo("Initial Sync completed successfully");
   return true;
}

//====================================================================
// STATE STORAGE
//====================================================================
string StateKey(ulong identifier, string suffix)
{
   return StringFormat("AQ15.%I64d.%I64d.%I64u.%s",
                       (long)AccountInfoInteger(ACCOUNT_LOGIN),
                       Magic, identifier, suffix);
}

int FindPositionState(ulong identifier)
{
   for(int i = 0; i < ArraySize(positionStates); i++)
      if(positionStates[i].identifier == identifier) return i;
   return -1;
}

double CalculateInitialRisk(string symbol, long type, double volume,
                            double entry, double sl)
{
   if(volume <= 0 || sl <= 0) return 0;

   ENUM_ORDER_TYPE orderType = (type == POSITION_TYPE_BUY) ? ORDER_TYPE_BUY : ORDER_TYPE_SELL;
   double profit = 0;
   if(!OrderCalcProfit(orderType, symbol, volume, entry, sl, profit)) return 0;
   if(profit >= 0) return 0;
   return MathAbs(profit);
}

void SavePositionState(SmartPositionState &state)
{
   GlobalVariableSet(StateKey(state.identifier, "RISK"),      state.initialRisk);
   GlobalVariableSet(StateKey(state.identifier, "INITIALSL"), state.initialSL);
   GlobalVariableSet(StateKey(state.identifier, "PEAK"),      state.peakProfit);
   GlobalVariableSet(StateKey(state.identifier, "PEAKR"),     state.peakR);
   GlobalVariableSet(StateKey(state.identifier, "ORIGTP"),    state.originalTP);
   GlobalVariableSet(StateKey(state.identifier, "TPEXT"),     (double)state.tpExtensionsCount);
   GlobalVariableSet(StateKey(state.identifier, "TPLASTMOD"), (double)state.lastTPModification);
}

void ClearPositionState(ulong identifier)
{
   GlobalVariableDel(StateKey(identifier, "RISK"));
   GlobalVariableDel(StateKey(identifier, "INITIALSL"));
   GlobalVariableDel(StateKey(identifier, "PEAK"));
   GlobalVariableDel(StateKey(identifier, "PEAKR"));
   GlobalVariableDel(StateKey(identifier, "ORIGTP"));
   GlobalVariableDel(StateKey(identifier, "TPEXT"));
   GlobalVariableDel(StateKey(identifier, "TPLASTMOD"));
}

//====================================================================
// TRACK POSITIONS
//====================================================================
void TrackPositions()
{
   for(int i = ArraySize(positionStates) - 1; i >= 0; i--)
   {
      if(!PositionSelectByTicket(positionStates[i].ticket))
      {
         ClearPositionState(positionStates[i].identifier);
         ReleaseManagementMutex(positionStates[i].identifier);
         ArrayRemove(positionStates, i, 1);
      }
   }

   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0) continue;
      if(!PositionSelectByTicket(ticket)) continue;

      if(ManagementScope == EA_POSITIONS_ONLY &&
         PositionGetInteger(POSITION_MAGIC) != Magic)
         continue;

      string symbol    = PositionGetString(POSITION_SYMBOL);
      string canonical = Canonical(symbol);
      if(canonical != "XAUUSD" && canonical != "EURUSD" && canonical != "GBPUSD") continue;

      ulong identifier = (ulong)PositionGetInteger(POSITION_IDENTIFIER);
      int   index      = FindPositionState(identifier);

      if(index < 0)
      {
         int size = ArraySize(positionStates);
         ArrayResize(positionStates, size + 1);
         index = size;

         positionStates[index].ticket       = ticket;
         positionStates[index].identifier   = identifier;
         positionStates[index].symbol       = symbol;
         positionStates[index].type         = PositionGetInteger(POSITION_TYPE);
         positionStates[index].volume       = PositionGetDouble(POSITION_VOLUME);
         positionStates[index].entry        = PositionGetDouble(POSITION_PRICE_OPEN);
         positionStates[index].initialSL    = PositionGetDouble(POSITION_SL);
         positionStates[index].originalTP   = PositionGetDouble(POSITION_TP);
         positionStates[index].peakProfit   = 0;
         positionStates[index].peakR        = 0;
         positionStates[index].currentR     = 0;
         positionStates[index].tpExtensionsCount  = 0;
         positionStates[index].lastTPModification = 0;
         positionStates[index].lastModification   = 0;
         positionStates[index].lastCloseAttempt   = 0;
         positionStates[index].breakEvenActivated = false;
         positionStates[index].profitLockActivated= false;
         positionStates[index].trailingActivated  = false;
         positionStates[index].tpTrailingActivated= false;
         positionStates[index].valid              = false;

         string riskKey = StateKey(identifier, "RISK");
         if(GlobalVariableCheck(riskKey))
         {
            positionStates[index].initialRisk = GlobalVariableGet(riskKey);
            positionStates[index].initialSL   = GlobalVariableGet(StateKey(identifier, "INITIALSL"));
         }
         else
         {
            positionStates[index].initialRisk = CalculateInitialRisk(
               symbol,
               positionStates[index].type,
               positionStates[index].volume,
               positionStates[index].entry,
               positionStates[index].initialSL
            );
            if(positionStates[index].initialRisk <= 0)
            {
               double pnt = SymbolInfoDouble(symbol, SYMBOL_POINT);
               if(pnt > 0)
               {
                  double fallback_sl = (positionStates[index].type == POSITION_TYPE_BUY)
                                       ? positionStates[index].entry - 200 * pnt
                                       : positionStates[index].entry + 200 * pnt;
                  positionStates[index].initialRisk = CalculateInitialRisk(
                     symbol,
                     positionStates[index].type,
                     positionStates[index].volume,
                     positionStates[index].entry,
                     fallback_sl
                  );
               }
               if(positionStates[index].initialRisk <= 0)
                  positionStates[index].initialRisk = 10.0;
            }
         }

         if(GlobalVariableCheck(StateKey(identifier, "PEAK")))
            positionStates[index].peakProfit = GlobalVariableGet(StateKey(identifier, "PEAK"));
         if(GlobalVariableCheck(StateKey(identifier, "PEAKR")))
            positionStates[index].peakR = GlobalVariableGet(StateKey(identifier, "PEAKR"));
         if(GlobalVariableCheck(StateKey(identifier, "ORIGTP")))
            positionStates[index].originalTP = GlobalVariableGet(StateKey(identifier, "ORIGTP"));
         if(GlobalVariableCheck(StateKey(identifier, "TPEXT")))
            positionStates[index].tpExtensionsCount = (int)GlobalVariableGet(StateKey(identifier, "TPEXT"));
         if(GlobalVariableCheck(StateKey(identifier, "TPLASTMOD")))
            positionStates[index].lastTPModification = (datetime)GlobalVariableGet(StateKey(identifier, "TPLASTMOD"));

         positionStates[index].valid = positionStates[index].initialRisk > 0;
         if(positionStates[index].valid) SavePositionState(positionStates[index]);
      }

      SmartPositionState state = positionStates[index];
      state.ticket = ticket;

      double profit = PositionGetDouble(POSITION_PROFIT) + PositionGetDouble(POSITION_SWAP);
      if(state.initialRisk <= 0) continue;

      state.currentR = profit / state.initialRisk;

      if(profit > state.peakProfit)
      {
         state.peakProfit = profit;
         state.peakR      = state.peakProfit / state.initialRisk;
         SavePositionState(state);
      }

      positionStates[index] = state;
   }

   g_diag_managed = ArraySize(positionStates);
   g_diag_best_r  = 0.0;
   for(int i = 0; i < ArraySize(positionStates); i++)
      if(positionStates[i].peakR > g_diag_best_r) g_diag_best_r = positionStates[i].peakR;
}

//====================================================================
// INDICATORS
//====================================================================
double ReadATR(int handle, int period)
{
   if(handle == INVALID_HANDLE) return 0;
   if(BarsCalculated(handle) < period + 1) return 0;

   double v[];
   ArraySetAsSeries(v, true);
   if(CopyBuffer(handle, 0, 1, 1, v) != 1) return 0;
   if(!MathIsValidNumber(v[0])) return 0;
   return MathMax(0.0, v[0]);
}

int ReadReversalScore(int rsi_handle, int ema_handle, string symbol, long type)
{
   if(rsi_handle == INVALID_HANDLE || ema_handle == INVALID_HANDLE) return 0;
   if(BarsCalculated(rsi_handle) < 4 || BarsCalculated(ema_handle) < 4) return 0;

   double rsi[], ema[];
   ArraySetAsSeries(rsi, true);
   ArraySetAsSeries(ema, true);

   if(CopyBuffer(rsi_handle, 0, 1, 3, rsi) != 3) return 0;
   if(CopyBuffer(ema_handle, 0, 1, 3, ema) != 3) return 0;

   MqlRates candles[];
   ArraySetAsSeries(candles, true);
   if(CopyRates(symbol, ReversalTimeframe, 1, 3, candles) != 3) return 0;

   int score = 0;
   if(type == POSITION_TYPE_BUY)
   {
      if(rsi[0] < rsi[1] && rsi[1] >= 65)     score++;
      if(candles[0].close < ema[0])           score++;
      if(candles[0].close < candles[0].open)  score++;
      if(candles[0].close < candles[1].close) score++;
   }
   else
   {
      if(rsi[0] > rsi[1] && rsi[1] <= 35)     score++;
      if(candles[0].close > ema[0])           score++;
      if(candles[0].close > candles[0].open)  score++;
      if(candles[0].close > candles[1].close) score++;
   }
   return score;
}

int ATRHandleFor(string symbol)
{
   string s = Canonical(symbol);
   if(s == "XAUUSD") return atrHandleXAU;
   if(s == "EURUSD") return atrHandleEUR;
   if(s == "GBPUSD") return atrHandleGBP;
   return INVALID_HANDLE;
}

int ATRPeriodFor(string symbol)
{
   return SymbolSettingInt(symbol, XAU_ATRPeriod, EUR_ATRPeriod);
}

int RSIRevHandleFor(string symbol)
{
   string s = Canonical(symbol);
   if(s == "XAUUSD") return rsiRevHandleXAU;
   if(s == "EURUSD") return rsiRevHandleEUR;
   if(s == "GBPUSD") return rsiRevHandleGBP;
   return INVALID_HANDLE;
}

int EMARevHandleFor(string symbol)
{
   string s = Canonical(symbol);
   if(s == "XAUUSD") return emaRevHandleXAU;
   if(s == "EURUSD") return emaRevHandleEUR;
   if(s == "GBPUSD") return emaRevHandleGBP;
   return INVALID_HANDLE;
}

int ADXTrendHandleFor(string symbol)
{
   string s = Canonical(symbol);
   if(s == "XAUUSD") return adxTrendHandleXAU;
   if(s == "EURUSD") return adxTrendHandleEUR;
   if(s == "GBPUSD") return adxTrendHandleGBP;
   return INVALID_HANDLE;
}

int EMATrendHandleFor(string symbol)
{
   string s = Canonical(symbol);
   if(s == "XAUUSD") return emaTrendHandleXAU;
   if(s == "EURUSD") return emaTrendHandleEUR;
   if(s == "GBPUSD") return emaTrendHandleGBP;
   return INVALID_HANDLE;
}

//====================================================================
// TREND VALIDATION (for Trailing TP)
//====================================================================
bool IsTrendStillValid(string symbol, long position_type)
{
   if(!TrailingTP_RequireTrend) return true;

   int adx_h = ADXTrendHandleFor(symbol);
   if(adx_h != INVALID_HANDLE && BarsCalculated(adx_h) >= 4)
   {
      double adx[];
      ArraySetAsSeries(adx, true);
      if(CopyBuffer(adx_h, 0, 1, 1, adx) == 1)
      {
         if(adx[0] < (double)TrailingTP_TrendADXMin)
         {
            if(EnableProtectionLogging)
               LogInfo(StringFormat("Trend invalid: ADX=%.1f < %d", adx[0], TrailingTP_TrendADXMin));
            return false;
         }
      }
   }

   int ema_h = EMATrendHandleFor(symbol);
   if(ema_h != INVALID_HANDLE && BarsCalculated(ema_h) >= 5)
   {
      double ema[];
      ArraySetAsSeries(ema, true);
      if(CopyBuffer(ema_h, 0, 1, 3, ema) == 3)
      {
         if(position_type == POSITION_TYPE_BUY)
         {
            if(!(ema[0] > ema[2]))
            {
               if(EnableProtectionLogging) LogInfo("Trend invalid: EMA not rising");
               return false;
            }
         }
         else
         {
            if(!(ema[0] < ema[2]))
            {
               if(EnableProtectionLogging) LogInfo("Trend invalid: EMA not falling");
               return false;
            }
         }
      }
   }

   return true;
}

//====================================================================
// PROTECTION CHECKS
//====================================================================
bool ShouldCloseGiveback(SmartPositionState &state)
{
   if(!EnableGivebackClose) return false;
   if(!state.valid)         return false;

   double activation      = SymbolSetting(state.symbol, XAU_GivebackActivationR, EUR_GivebackActivationR);
   double maximumGiveback = SymbolSetting(state.symbol, XAU_MaxGivebackR,        EUR_MaxGivebackR);

   if(state.peakR < activation) return false;
   double giveback = state.peakR - state.currentR;
   if(giveback < maximumGiveback) return false;

   if(EnableProtectionLogging)
      LogWarn(StringFormat("GIVEBACK: %s Ticket=%I64u Peak=%.2fR Current=%.2fR",
                           state.symbol, state.ticket, state.peakR, state.currentR));
   return true;
}

bool ShouldCloseReversal(SmartPositionState &state)
{
   if(!EnableEarlyReversalClose) return false;

   double activation = SymbolSetting(state.symbol, XAU_ReversalActivationR, EUR_ReversalActivationR);
   if(state.currentR < activation) return false;

   int requiredScore = SymbolSettingInt(state.symbol, XAU_ReversalMinScore, EUR_ReversalMinScore);
   int rsi_h = RSIRevHandleFor(state.symbol);
   int ema_h = EMARevHandleFor(state.symbol);
   int score = ReadReversalScore(rsi_h, ema_h, state.symbol, state.type);
   if(score < requiredScore) return false;

   if(EnableProtectionLogging)
      LogWarn(StringFormat("REVERSAL: %s Ticket=%I64u Score=%d R=%.2f",
                           state.symbol, state.ticket, score, state.currentR));
   return true;
}

//====================================================================
// SAFE CLOSE
//====================================================================
bool ClosePositionSafely(SmartPositionState &state, string reason)
{
   if(!PositionSelectByTicket(state.ticket)) return false;

   ulong live_id = (ulong)PositionGetInteger(POSITION_IDENTIFIER);
   if(live_id != state.identifier)
   {
      LogWarn(StringFormat("CLOSE skipped: identifier mismatch ticket=%I64u", state.ticket));
      return false;
   }

   datetime now = TimeCurrent();
   if(now - state.lastCloseAttempt < CloseRetryCooldownSeconds) return false;

   if(!AcquireManagementMutex(state.identifier, 5))
   {
      if(EnableProtectionLogging) LogWarn("Close skipped: management mutex busy");
      return false;
   }

   bool result = false;
   state.lastCloseAttempt = now;

   bool sent = trade.PositionClose(state.ticket);
   uint retcode = trade.ResultRetcode();

   if(!sent || (retcode != TRADE_RETCODE_DONE && retcode != TRADE_RETCODE_DONE_PARTIAL))
   {
      LogError(StringFormat("CLOSE FAILED Ticket=%I64u Retcode=%u", state.ticket, retcode));
   }
   else if(PositionSelectByTicket(state.ticket))
   {
      LogWarn(StringFormat("CLOSE NOT FULLY CONFIRMED Ticket=%I64u", state.ticket));
   }
   else
   {
      LogInfo(StringFormat("POSITION CLOSED Ticket=%I64u Reason=%s", state.ticket, reason));
      result = true;
   }

   ReleaseManagementMutex(state.identifier);
   return result;
}

//====================================================================
// SAFE SL MODIFY
//====================================================================
bool ModifyStopLossSafely(SmartPositionState &state, double proposedSL)
{
   if(proposedSL <= 0) return false;
   if(!PositionSelectByTicket(state.ticket)) return false;

   ulong live_id = (ulong)PositionGetInteger(POSITION_IDENTIFIER);
   if(live_id != state.identifier)
   {
      LogWarn(StringFormat("MODIFY skipped: identifier mismatch ticket=%I64u", state.ticket));
      return false;
   }

   datetime now = TimeCurrent();
   if(now - state.lastModification < ModificationCooldownSeconds) return false;

   MqlTick tick;
   if(!SymbolInfoTick(state.symbol, tick)) return false;

   double point     = SymbolInfoDouble(state.symbol, SYMBOL_POINT);
   double tickSize  = SymbolInfoDouble(state.symbol, SYMBOL_TRADE_TICK_SIZE);
   if(point <= 0 || tickSize <= 0) return false;

   long stops  = SymbolInfoInteger(state.symbol, SYMBOL_TRADE_STOPS_LEVEL);
   long freeze = SymbolInfoInteger(state.symbol, SYMBOL_TRADE_FREEZE_LEVEL);
   double minimumDistance = (MathMax(stops, freeze) + MinStopDistanceBuffer) * point;

   double currentSL = PositionGetDouble(POSITION_SL);
   double currentTP = PositionGetDouble(POSITION_TP);
   double newSL     = proposedSL;

   if(state.type == POSITION_TYPE_BUY)
   {
      newSL = MathFloor(newSL / tickSize) * tickSize;
      if(newSL >= tick.bid - minimumDistance)                 return false;
      if(currentSL > 0 && newSL <= currentSL + tickSize*0.5)  return false;
   }
   else
   {
      newSL = MathCeil(newSL / tickSize) * tickSize;
      if(newSL <= tick.ask + minimumDistance)                 return false;
      if(currentSL > 0 && newSL >= currentSL - tickSize*0.5)  return false;
   }

   int digits = (int)SymbolInfoInteger(state.symbol, SYMBOL_DIGITS);
   newSL = NormalizeDouble(newSL, digits);

   if(!AcquireManagementMutex(state.identifier, 5))
   {
      if(EnableProtectionLogging) LogWarn("SL modify skipped: mgmt mutex busy");
      return false;
   }

   bool result = false;
   state.lastModification = now;

   bool sent = trade.PositionModify(state.ticket, newSL, currentTP);
   uint retcode = trade.ResultRetcode();

   if(!sent || retcode != TRADE_RETCODE_DONE)
   {
      LogWarn(StringFormat("SL MODIFY FAILED Ticket=%I64u Retcode=%u", state.ticket, retcode));
   }
   else
   {
      if(PositionSelectByTicket(state.ticket))
      {
         double confirmed = PositionGetDouble(POSITION_SL);
         if(MathAbs(confirmed - newSL) <= tickSize * 0.5)
         {
            if(EnableProtectionLogging)
               LogInfo(StringFormat("SL UPDATED %s Ticket=%I64u NewSL=%.5f",
                                    state.symbol, state.ticket, newSL));
            result = true;
         }
         else
         {
            LogWarn(StringFormat("SL modify not confirmed ticket=%I64u got=%.5f wanted=%.5f",
                                 state.ticket, confirmed, newSL));
         }
      }
   }

   ReleaseManagementMutex(state.identifier);
   return result;
}

//====================================================================
// TP EXTENSION (Trailing TP)
//====================================================================
bool CanExtendTP(SmartPositionState &state, double current_price, double atr)
{
   if(!EnableTrailingTP) return false;
   if(!SymbolSettingBool(state.symbol, XAU_EnableTrailingTP, EUR_EnableTrailingTP)) return false;
   if(!state.valid) return false;
   if(atr <= 0) return false;

   double startR = SymbolSetting(state.symbol, XAU_TrailingTP_StartR, EUR_TrailingTP_StartR);
   if(state.currentR < startR) return false;

   int maxExt = SymbolSettingInt(state.symbol, XAU_TrailingTP_MaxExtensions, EUR_TrailingTP_MaxExtensions);
   if(state.tpExtensionsCount >= maxExt) return false;

   if(TimeCurrent() - state.lastTPModification < TrailingTP_CooldownSeconds) return false;

   if(!IsTrendStillValid(state.symbol, state.type)) return false;

   return true;
}

bool ExtendTakeProfitSafely(SmartPositionState &state, MqlTick &tick, double atr)
{
   if(atr <= 0) return false;
   if(!PositionSelectByTicket(state.ticket)) return false;

   ulong live_id = (ulong)PositionGetInteger(POSITION_IDENTIFIER);
   if(live_id != state.identifier) return false;

   double current_price = (state.type == POSITION_TYPE_BUY) ? tick.bid : tick.ask;
   double current_tp    = PositionGetDouble(POSITION_TP);
   double current_sl    = PositionGetDouble(POSITION_SL);

   if(current_tp <= 0) return false;

   double distance_ATR   = SymbolSetting(state.symbol, XAU_TrailingTP_DistanceATR,  EUR_TrailingTP_DistanceATR);
   double proximity_ATR  = SymbolSetting(state.symbol, XAU_TrailingTP_ProximityATR, EUR_TrailingTP_ProximityATR);

   double distance_to_tp = MathAbs(current_tp - current_price);
   double proximity      = proximity_ATR * atr;

   if(distance_to_tp > proximity) return false;

   double new_tp = (state.type == POSITION_TYPE_BUY)
                   ? current_price + distance_ATR * atr
                   : current_price - distance_ATR * atr;

   if(state.type == POSITION_TYPE_BUY)
   {
      if(new_tp <= current_tp) return false;
   }
   else
   {
      if(new_tp >= current_tp) return false;
   }

   double tickSize = SymbolInfoDouble(state.symbol, SYMBOL_TRADE_TICK_SIZE);
   if(tickSize <= 0) return false;

   double point = SymbolInfoDouble(state.symbol, SYMBOL_POINT);
   if(point <= 0) return false;

   if(MathAbs(new_tp - current_tp) < TrailingTP_MinDeltaATR * atr) return false;

   new_tp = NormalizePrice(state.symbol, new_tp);
   if(new_tp <= 0) return false;

   long stops = SymbolInfoInteger(state.symbol, SYMBOL_TRADE_STOPS_LEVEL);
   double minDistance = MathMax((double)stops, 1.0) * point;

   if(state.type == POSITION_TYPE_BUY)
   {
      if(new_tp < current_price + minDistance) return false;
   }
   else
   {
      if(new_tp > current_price - minDistance) return false;
   }

   if(new_tp <= 0) return false;

   if(!AcquireManagementMutex(state.identifier, 5))
   {
      if(EnableProtectionLogging) LogWarn("TP extension skipped: mgmt mutex busy");
      return false;
   }

   bool result = false;

   bool sent = trade.PositionModify(state.ticket, current_sl, new_tp);
   uint retcode = trade.ResultRetcode();

   if(!sent || retcode != TRADE_RETCODE_DONE)
   {
      LogWarn(StringFormat("TP EXTEND FAILED Ticket=%I64u Retcode=%u", state.ticket, retcode));
   }
   else
   {
      if(PositionSelectByTicket(state.ticket))
      {
         double confirmed = PositionGetDouble(POSITION_TP);
         if(MathAbs(confirmed - new_tp) <= tickSize * 0.5)
         {
            if(EnableProtectionLogging)
               LogInfo(StringFormat("TP EXTENDED %s Ticket=%I64u Old=%.5f New=%.5f (ext #%d)",
                                    state.symbol, state.ticket, current_tp, new_tp,
                                    state.tpExtensionsCount + 1));

            state.tpExtensionsCount++;
            state.lastTPModification = TimeCurrent();
            state.tpTrailingActivated = true;
            g_diag_tp_ext_total++;

            SavePositionState(state);
            ReportTPExtension(state.symbol, state.identifier, state.tpExtensionsCount, current_tp, new_tp);

            result = true;
         }
         else
         {
            LogWarn(StringFormat("TP modify not confirmed ticket=%I64u got=%.5f wanted=%.5f",
                                 state.ticket, confirmed, new_tp));
         }
      }
   }

   ReleaseManagementMutex(state.identifier);
   return result;
}

//====================================================================
// MANAGE POSITIONS
//====================================================================
void ManagePositions()
{
   if(!EnableSmartPositionManager) return;

   for(int i = 0; i < ArraySize(positionStates); i++)
   {
      SmartPositionState state = positionStates[i];
      if(!state.valid) continue;
      if(!PositionSelectByTicket(state.ticket)) continue;

      double entry = PositionGetDouble(POSITION_PRICE_OPEN);
      double tp    = PositionGetDouble(POSITION_TP);

      MqlTick tick;
      if(!SymbolInfoTick(state.symbol, tick)) continue;

      double currentPrice = (state.type == POSITION_TYPE_BUY) ? tick.bid : tick.ask;

      // 1) Giveback close
      if(ShouldCloseGiveback(state))
      {
         ClosePositionSafely(state, "PROFIT_GIVEBACK");
         positionStates[i] = state;
         continue;
      }

      // 2) Early reversal close
      if(ShouldCloseReversal(state))
      {
         ClosePositionSafely(state, "EARLY_REVERSAL");
         positionStates[i] = state;
         continue;
      }

      double proposedSL = 0;

      // 3) Break even
      double breakEvenR = SymbolSetting(state.symbol, XAU_BreakEvenR, EUR_BreakEvenR);
      if(EnableBreakEven && state.currentR >= breakEvenR && !state.breakEvenActivated)
         proposedSL = entry;

      // 4) Profit lock
      double profitLockR = SymbolSetting(state.symbol, XAU_ProfitLockR, EUR_ProfitLockR);
      if(EnableProfitLock && state.currentR >= profitLockR && !state.profitLockActivated)
      {
         double lockR = SymbolSetting(state.symbol, XAU_MinProfitLockR, EUR_MinProfitLockR);
         double lockedMoney = state.initialRisk * lockR;
         double tickValue = SymbolInfoDouble(state.symbol, SYMBOL_TRADE_TICK_VALUE);
         double tickSize  = SymbolInfoDouble(state.symbol, SYMBOL_TRADE_TICK_SIZE);

         if(tickValue > 0 && tickSize > 0 && state.volume > 0)
         {
            double distance = lockedMoney / (tickValue * state.volume) * tickSize;
            double lockSL = (state.type == POSITION_TYPE_BUY) ? entry + distance : entry - distance;

            if(proposedSL <= 0) proposedSL = lockSL;
            else if(state.type == POSITION_TYPE_BUY) proposedSL = MathMax(proposedSL, lockSL);
            else                                     proposedSL = MathMin(proposedSL, lockSL);
         }
      }

      // 5) ATR trailing SL
      double trailingStart = SymbolSetting(state.symbol, XAU_TrailingStartR, EUR_TrailingStartR);
      if(EnableDynamicTrailing && state.currentR >= trailingStart)
      {
         int    atrHandle   = ATRHandleFor(state.symbol);
         int    atrPeriod   = ATRPeriodFor(state.symbol);
         double atrMultiplier = SymbolSetting(state.symbol, XAU_ATRMultiplier, EUR_ATRMultiplier);
         double atr = ReadATR(atrHandle, atrPeriod);

         if(atr > 0)
         {
            double distance   = atr * atrMultiplier;
            double trailingSL = (state.type == POSITION_TYPE_BUY)
                                ? currentPrice - distance
                                : currentPrice + distance;

            if(proposedSL <= 0) proposedSL = trailingSL;
            else if(state.type == POSITION_TYPE_BUY) proposedSL = MathMax(proposedSL, trailingSL);
            else                                     proposedSL = MathMin(proposedSL, trailingSL);
         }
      }

      // 6) TP progress protection
      if(EnableTPProtection && tp > 0)
      {
         double targetDistance   = (state.type == POSITION_TYPE_BUY) ? tp - entry : entry - tp;
         double progressDistance = (state.type == POSITION_TYPE_BUY) ? currentPrice - entry : entry - currentPrice;

         if(targetDistance > 0 && progressDistance > 0)
         {
            double progress   = progressDistance / targetDistance * 100.0;
            double activation = SymbolSetting(state.symbol, XAU_TPProtectionPct, EUR_TPProtectionPct);

            if(progress >= activation)
            {
               double protectedSL = (state.type == POSITION_TYPE_BUY)
                                    ? entry + progressDistance * 0.50
                                    : entry - progressDistance * 0.50;

               if(proposedSL <= 0) proposedSL = protectedSL;
               else if(state.type == POSITION_TYPE_BUY) proposedSL = MathMax(proposedSL, protectedSL);
               else                                     proposedSL = MathMin(proposedSL, protectedSL);
            }
         }
      }

      // 7) Apply SL modification
      if(proposedSL > 0)
      {
         if(ModifyStopLossSafely(state, proposedSL))
         {
            if(state.currentR >= breakEvenR)    state.breakEvenActivated  = true;
            if(state.currentR >= profitLockR)   state.profitLockActivated = true;
            if(state.currentR >= trailingStart) state.trailingActivated   = true;
         }
      }

      // 8) Trailing TP extension
      if(EnableTrailingTP &&
         SymbolSettingBool(state.symbol, XAU_EnableTrailingTP, EUR_EnableTrailingTP))
      {
         int    atrHandle = ATRHandleFor(state.symbol);
         int    atrPeriod = ATRPeriodFor(state.symbol);
         double atr       = ReadATR(atrHandle, atrPeriod);

         if(CanExtendTP(state, currentPrice, atr))
         {
            ExtendTakeProfitSafely(state, tick, atr);
         }
      }

      positionStates[i] = state;
   }
}

//====================================================================
// DIAGNOSTICS PANEL
//====================================================================
void UpdateDiagnosticsPanel()
{
   if(!ShowDiagnosticsPanel) return;

   string prefix = "ALQASEMY_";

   string backend_state = backend_ready ? "READY" : "OFFLINE";
   color  backend_color = backend_ready ? clrLime : clrOrange;

   string info1 = StringFormat("ALQASEMY v15.5 | %s | Login=%I64d",
                               backend_state,
                               (long)AccountInfoInteger(ACCOUNT_LOGIN));
   string info2 = StringFormat("Managed=%d | Synced=%d | Best R=%.2f | TPext=%d | Mgmt=%d/%d/%d",
                               g_diag_managed, g_diag_synced, g_diag_best_r, g_diag_tp_ext_total,
                               g_diag_mgmt_received, g_diag_mgmt_executed, g_diag_mgmt_failed);
   string info3 = g_last_error == "" ? "Last error: none" : "Last error: " + g_last_error;

   for(int i = 0; i < 3; i++)
   {
      string name = prefix + IntegerToString(i);
      if(ObjectFind(0, name) < 0)
      {
         ObjectCreate(0, name, OBJ_LABEL, 0, 0, 0);
         ObjectSetInteger(0, name, OBJPROP_CORNER, CORNER_LEFT_UPPER);
         ObjectSetInteger(0, name, OBJPROP_XDISTANCE, 10);
         ObjectSetInteger(0, name, OBJPROP_YDISTANCE, 20 + i * 16);
         ObjectSetString (0, name, OBJPROP_FONT, "Consolas");
         ObjectSetInteger(0, name, OBJPROP_FONTSIZE, 9);
         ObjectSetInteger(0, name, OBJPROP_SELECTABLE, false);
         ObjectSetInteger(0, name, OBJPROP_BACK, false);
      }
   }

   ObjectSetString (0, prefix + "0", OBJPROP_TEXT, info1);
   ObjectSetInteger(0, prefix + "0", OBJPROP_COLOR, backend_color);

   ObjectSetString (0, prefix + "1", OBJPROP_TEXT, info2);
   ObjectSetInteger(0, prefix + "1", OBJPROP_COLOR, clrWhite);

   ObjectSetString (0, prefix + "2", OBJPROP_TEXT, info3);
   ObjectSetInteger(0, prefix + "2", OBJPROP_COLOR, g_last_error == "" ? clrSilver : clrRed);
}

void DestroyDiagnosticsPanel()
{
   for(int i = 0; i < 3; i++)
   {
      string name = "ALQASEMY_" + IntegerToString(i);
      if(ObjectFind(0, name) >= 0) ObjectDelete(0, name);
   }
}

//====================================================================
// SYNC STATE MACHINE
//====================================================================
void RunSyncStep()
{
   switch(sync_step)
   {
      case SYNC_HEARTBEAT:
         if(!SyncHeartbeatAndAccount())
         {
            LogWarn("Heartbeat failed — pausing trading (fail-closed)");
            backend_ready = false;
         }
         break;

      case SYNC_POSITIONS:
         if(!SyncPositions()) { LogError("Position snapshot sync failed; pausing backend commands"); backend_ready = false; }
         break;
      case SYNC_PENDING:
         if(!SyncPendingOrders()) { LogError("Pending-order snapshot sync failed; pausing backend commands"); backend_ready = false; }
         break;
      // Specs and historical candles are bootstrapped once in PerformInitialSync().
      // Live candle sync is event-driven by the latest closed broker bar.
      case SYNC_SYMBOL_EUR:
      case SYNC_SYMBOL_XAU:
      case SYNC_SYMBOL_GBP:
         break;
      case SYNC_HISTORY:
         // Trade history is synchronized on its own 15-minute cadence below.
         break;

      case SYNC_WRAP:
         sync_step = SYNC_HEARTBEAT;
         return;

      default: break;
   }

   int next = (int)sync_step + 1;
   if(next > (int)SYNC_WRAP) next = (int)SYNC_HEARTBEAT;
   sync_step = (ENUM_SYNC_STEP)next;
}

//====================================================================
// LIFECYCLE
//====================================================================
bool ValidateRiskInputs(string &reason)
{
   if(!MathIsValidNumber(MaxRiskPerTradePct) || MaxRiskPerTradePct <= 0.0 || MaxRiskPerTradePct > 5.0)
   { reason = "INVALID_MAX_RISK_PER_TRADE_PCT"; return false; }
   if(!MathIsValidNumber(MaxDailyLossPct) || MaxDailyLossPct <= 0.0 || MaxDailyLossPct > 100.0)
   { reason = "INVALID_MAX_DAILY_LOSS_PCT"; return false; }
   if(!MathIsValidNumber(MaxDrawdownPct) || MaxDrawdownPct <= 0.0 || MaxDrawdownPct > 100.0)
   { reason = "INVALID_MAX_DRAWDOWN_PCT"; return false; }
   if(!MathIsValidNumber(MaxSymbolExposureLots) || MaxSymbolExposureLots <= 0.0)
   { reason = "INVALID_MAX_SYMBOL_EXPOSURE_LOTS"; return false; }
   if(!MathIsValidNumber(MinMarginLevelPct) || MinMarginLevelPct <= 0.0)
   { reason = "INVALID_MIN_MARGIN_LEVEL_PCT"; return false; }
   if(!MathIsValidNumber(MaxSpreadPips) || MaxSpreadPips <= 0.0 ||
      !MathIsValidNumber(MaxDeviationPips) || MaxDeviationPips <= 0.0)
   { reason = "INVALID_SPREAD_OR_DEVIATION_LIMIT"; return false; }
   if(MaxOpenPositionsTotal < 1 || MaxOpenPositionsPerSymbol < 1 ||
      MaxPendingOrdersTotal < 0 || MaxPendingOrdersPerSymbol < 0)
   { reason = "INVALID_POSITION_OR_PENDING_LIMIT"; return false; }
   if(MaxCommandAgeSeconds < 60 || MaxCommandAgeSeconds > 3600 ||
      MinCommandAgeSeconds < 0 || MinCommandAgeSeconds >= MaxCommandAgeSeconds)
   { reason = "INVALID_COMMAND_AGE_WINDOW"; return false; }
   if(MutexTTLSeconds < 10 || Magic <= 0)
   { reason = "INVALID_MUTEX_OR_MAGIC_CONFIGURATION"; return false; }
   if(UseManualRiskFallback)
   { reason = "MANUAL_RISK_FALLBACK_MUST_REMAIN_DISABLED"; return false; }
   return true;
}


int OnInit()
{
   string risk_reason = "";
   if(!ValidateRiskInputs(risk_reason))
   {
      LogError("RISK_CONFIGURATION_INVALID: " + risk_reason);
      return INIT_PARAMETERS_INCORRECT;
   }
   if(BrokerServerTimeZone == "")
   {
      LogError("BROKER_SERVER_TIMEZONE_REQUIRED: set the broker's IANA timezone before enabling the EA.");
      return INIT_PARAMETERS_INCORRECT;
   }
   trade.SetExpertMagicNumber(Magic);
   trade.SetDeviationInPoints((ulong)PipsToPoints(_Symbol, MaxDeviationPips));

   ema_handle = iMA (_Symbol, _Period, 200, 0, MODE_EMA, PRICE_CLOSE);
   if(ema_handle != INVALID_HANDLE) ChartIndicatorAdd(0, 0, ema_handle);
   rsi_handle = iRSI(_Symbol, _Period, 14, PRICE_CLOSE);
   if(rsi_handle != INVALID_HANDLE) ChartIndicatorAdd(0, ChartIndicatorsTotal(0, 0), rsi_handle);
   adx_handle = iADX(_Symbol, _Period, 14);
   if(adx_handle != INVALID_HANDLE) ChartIndicatorAdd(0, ChartIndicatorsTotal(0, 0), adx_handle);

   atrHandleXAU = iATR(SymbolXAU, ATRTimeframe, XAU_ATRPeriod);
   atrHandleEUR = iATR(SymbolEUR, ATRTimeframe, EUR_ATRPeriod);
   atrHandleGBP = iATR(SymbolGBP, ATRTimeframe, EUR_ATRPeriod);

   rsiRevHandleXAU = iRSI(SymbolXAU, ReversalTimeframe, XAU_ReversalRSIPeriod, PRICE_CLOSE);
   rsiRevHandleEUR = iRSI(SymbolEUR, ReversalTimeframe, EUR_ReversalRSIPeriod, PRICE_CLOSE);
   rsiRevHandleGBP = iRSI(SymbolGBP, ReversalTimeframe, EUR_ReversalRSIPeriod, PRICE_CLOSE);
   emaRevHandleXAU = iMA (SymbolXAU, ReversalTimeframe, XAU_ReversalEMAPeriod, 0, MODE_EMA, PRICE_CLOSE);
   emaRevHandleEUR = iMA (SymbolEUR, ReversalTimeframe, EUR_ReversalEMAPeriod, 0, MODE_EMA, PRICE_CLOSE);
   emaRevHandleGBP = iMA (SymbolGBP, ReversalTimeframe, EUR_ReversalEMAPeriod, 0, MODE_EMA, PRICE_CLOSE);

   adxTrendHandleXAU = iADX(SymbolXAU, ATRTimeframe, 14);
   adxTrendHandleEUR = iADX(SymbolEUR, ATRTimeframe, 14);
   adxTrendHandleGBP = iADX(SymbolGBP, ATRTimeframe, 14);
   emaTrendHandleXAU = iMA (SymbolXAU, ATRTimeframe, TrailingTP_TrendEMAPeriod, 0, MODE_EMA, PRICE_CLOSE);
   emaTrendHandleEUR = iMA (SymbolEUR, ATRTimeframe, TrailingTP_TrendEMAPeriod, 0, MODE_EMA, PRICE_CLOSE);
   emaTrendHandleGBP = iMA (SymbolGBP, ATRTimeframe, TrailingTP_TrendEMAPeriod, 0, MODE_EMA, PRICE_CLOSE);

   EventSetTimer(1);
   ResetDailyRiskState(true);
   UpdateHighWater();

   g_exec_mutex_key   = MutexName();
   g_exec_mutex_token = BuildInstanceToken();

   LogInfo("Broker server timezone configured: " + BrokerServerTimeZone);

   if(WarnIfSyncScopeWide && SyncScope == ALL_ACCOUNT_POSITIONS)
      LogWarn("SyncScope = ALL_ACCOUNT_POSITIONS. Make sure Backend DB keys rows by (account_number, magic, ticket).");

   LogInfo(StringFormat("v15.5 started | Login=%I64d | EURUSD=%s | GBPUSD=%s | XAUUSD=%s | MgmtScope=%s | SyncScope=%s | TrailingTP=%s | MgmtPoll=%s",
                        (long)AccountInfoInteger(ACCOUNT_LOGIN),
                        EnableEURUSDTrading ? "ON" : "OFF",
                        EnableGBPUSDTrading ? "ON" : "OFF",
                        EnableXAUUSDTrading ? "ON" : "OFF",
                        EnumToString(ManagementScope),
                        EnumToString(SyncScope),
                        EnableTrailingTP ? "ON" : "OFF",
                        EnablePositionMgmtPoll ? "ON" : "OFF"));

   return INIT_SUCCEEDED;
}

void OnDeinit(const int reason)
{
   EventKillTimer();
   ReleaseExecutionMutex();

   if(ema_handle != INVALID_HANDLE) IndicatorRelease(ema_handle);
   if(rsi_handle != INVALID_HANDLE) IndicatorRelease(rsi_handle);
   if(adx_handle != INVALID_HANDLE) IndicatorRelease(adx_handle);

   if(atrHandleXAU    != INVALID_HANDLE) IndicatorRelease(atrHandleXAU);
   if(atrHandleEUR    != INVALID_HANDLE) IndicatorRelease(atrHandleEUR);
   if(atrHandleGBP    != INVALID_HANDLE) IndicatorRelease(atrHandleGBP);
   if(rsiRevHandleXAU != INVALID_HANDLE) IndicatorRelease(rsiRevHandleXAU);
   if(rsiRevHandleEUR != INVALID_HANDLE) IndicatorRelease(rsiRevHandleEUR);
   if(rsiRevHandleGBP != INVALID_HANDLE) IndicatorRelease(rsiRevHandleGBP);
   if(emaRevHandleXAU != INVALID_HANDLE) IndicatorRelease(emaRevHandleXAU);
   if(emaRevHandleEUR != INVALID_HANDLE) IndicatorRelease(emaRevHandleEUR);
   if(emaRevHandleGBP != INVALID_HANDLE) IndicatorRelease(emaRevHandleGBP);

   if(adxTrendHandleXAU != INVALID_HANDLE) IndicatorRelease(adxTrendHandleXAU);
   if(adxTrendHandleEUR != INVALID_HANDLE) IndicatorRelease(adxTrendHandleEUR);
   if(adxTrendHandleGBP != INVALID_HANDLE) IndicatorRelease(adxTrendHandleGBP);
   if(emaTrendHandleXAU != INVALID_HANDLE) IndicatorRelease(emaTrendHandleXAU);
   if(emaTrendHandleEUR != INVALID_HANDLE) IndicatorRelease(emaTrendHandleEUR);
   if(emaTrendHandleGBP != INVALID_HANDLE) IndicatorRelease(emaTrendHandleGBP);

   for(int i = 0; i < ArraySize(positionStates); i++)
      ReleaseManagementMutex(positionStates[i].identifier);

   DestroyDiagnosticsPanel();
   ArrayFree(positionStates);

   LogInfo(StringFormat("v15.5 stopped. reason=%d", reason));
}

void OnTimer()
{
   datetime now = TimeCurrent();

   ResetDailyRiskState(false);
   UpdateHighWater();

   if(now - last_management >= ManagementIntervalSeconds)
   {
      TrackPositions();
      ManagePositions();
      last_management = now;
   }

   if(!backend_ready)
   {
      if(PerformInitialSync())
      {
         backend_ready = true;
         LogInfo("Backend READY");
         last_heartbeat_time = now;
         sync_step = SYNC_POSITIONS;
      }
      else
      {
         LogWarn("Backend NOT ready — retrying next cycle");
      }

      UpdateDiagnosticsPanel();
      return;
   }

   SyncNewClosedCandles();

   if(now - last_history_sync >= MathMax(300,HistorySyncSeconds))
   {
      if(!SyncHistoryDeals()) LogWarn("Trade history sync failed; will retry on next history interval");
      last_history_sync = now;
   }

   if(now - last_quote_sync_time >= MathMax(5,QuoteSyncSeconds))
   {
      if(!SyncMarketQuotes())
         LogWarn("Live quote sync failed or no fresh symbol ticks; backend entry gate will remain closed");
      last_quote_sync_time = now;
   }

   if(now - last_sync_step_time >= SyncIntervalSeconds)
   {
      RunSyncStep();
      last_sync_step_time = now;
      // Do not continue into either command poll after a critical sync failure.
      if(!backend_ready)
      {
         UpdateDiagnosticsPanel();
         return;
      }
   }

   if(now - last_poll >= MathMax(5,PollSeconds))
   {
      last_poll = now;
      Poll();
   }

   if(EnablePositionMgmtPoll && now - last_mgmt_poll >= MathMax(3,PositionMgmtPollSeconds))
   {
      last_mgmt_poll = now;
      PollPositionCommands();
   }

   ulong now_ms = GetTickCount64();
   if(now_ms - last_diag_ms >= (ulong)DiagnosticsUpdateMs)
   {
      UpdateDiagnosticsPanel();
      last_diag_ms = now_ms;
   }
}

void OnTick()
{
   if(!EnableSmartPositionManager) return;

   ulong now_ms = GetTickCount64();
   if(now_ms - last_manage_ms < (ulong)ManagementThrottleMs) return;
   last_manage_ms = now_ms;

   TrackPositions();
   ManagePositions();
}

void OnTradeTransaction(const MqlTradeTransaction &trans,
                        const MqlTradeRequest    &request,
                        const MqlTradeResult     &result)
{
   if(trans.type == TRADE_TRANSACTION_DEAL_ADD ||
      trans.type == TRADE_TRANSACTION_POSITION)
   {
      TrackPositions();
   }
}
//+------------------------------------------------------------------+
//| END OF ALQASEMY TRADER EA v15.5                                  |
//+------------------------------------------------------------------+
