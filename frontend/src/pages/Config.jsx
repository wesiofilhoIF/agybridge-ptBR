import {
  AlertCircle,
  BarChart3,
  Check,
  CheckCircle2,
  Copy,
  Cpu,
  Eye,
  EyeOff,
  Filter,
  Info,
  Loader2,
  Lock,
  Network,
  Plus,
  RefreshCw,
  Save,
  Search,
  Shield,
  Sliders,
  Trash2,
  Zap,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import Modal from "../components/Modal";
import Select from "../components/Select";
import api from "../api";

function CsvNumbersField({ value, onChange, placeholder }) {
  const [text, setText] = useState(() =>
    Array.isArray(value) ? value.join(", ") : ""
  );

  useEffect(() => {
    setText(Array.isArray(value) ? value.join(", ") : "");
  }, [value]);

  const parseToNumbers = (raw) => {
    return raw
      .split(/[,，\s]+/)
      .map((s) => s.trim())
      .filter((s) => /^\d+$/.test(s))
      .map(Number)
      .filter((n) => n >= 100 && n <= 599);
  };

  const handleBlur = () => {
    const numbers = parseToNumbers(text);
    onChange(numbers);
    setText(numbers.join(", "));
  };

  const handleChange = (e) => {
    const raw = e.target.value;
    setText(raw);
    onChange(parseToNumbers(raw));
  };

  return (
    <input
      type="text"
      value={text}
      onChange={handleChange}
      onBlur={handleBlur}
      placeholder={placeholder}
      className="w-full px-3.5 py-2.5 bg-dark-900 border border-dark-600 rounded-xl text-sm text-white placeholder-gray-500 font-mono focus:outline-none focus:border-purple-500 transition-colors"
    />
  );
}

function LinesField({ value, onChange, placeholder }) {
  const toText = (v) => (Array.isArray(v) ? v.join("\n") : v ?? "");
  const [text, setText] = useState(() => toText(value));
  const focusedRef = useRef(false);

  useEffect(() => {
    if (!focusedRef.current) setText(toText(value));
  }, [value]);

  const commitText = (raw) => {
    const lines = raw
      .split(/\r?\n/)
      .map((w) => w.replace(/\s+$/, ""))
      .filter((w) => w.trim() !== "");
    onChange(lines);
  };

  return (
    <textarea
      value={text}
      onFocus={() => {
        focusedRef.current = true;
      }}
      onChange={(e) => {
        const raw = e.target.value;
        setText(raw);
        commitText(raw);
      }}
      onBlur={() => {
        focusedRef.current = false;
        commitText(text);
      }}
      placeholder={placeholder}
      rows={5}
      className="w-full px-3.5 py-2.5 bg-dark-900 border border-dark-600 rounded-xl text-xs text-white placeholder-gray-500 font-mono focus:outline-none focus:border-purple-500"
    />
  );
}

// 5 Kategori Terstruktur & Bersih
const CATEGORIES = [
  { id: "all", label: "Todas", icon: Sliders },
  { id: "security", label: "Segurança e servidor", icon: Shield },
  { id: "routing", label: "Rede e roteamento", icon: Network },
  { id: "models", label: "Modelos e respostas", icon: Cpu },
  { id: "stability", label: "Estabilidade e novas tentativas", icon: RefreshCw },
  { id: "logs", label: "Registros e análise", icon: BarChart3 },
];

const CONFIG_GROUPS = [
  {
    category: "security",
    title: "Configuração do host e chave de acesso",
    description: "Defina a identidade de rede e as senhas de acesso à API e ao painel.",
    fields: [
      {
        key: "host",
        label: "Interface de rede do servidor",
        type: "text",
        note: "Use 0.0.0.0 para escutar em todas as interfaces de rede (aplicado após reiniciar)",
      },
      {
        key: "port",
        label: "Porta do serviço HTTP",
        type: "number",
        note: "Porta do serviço web e do gateway (aplicada após reiniciar)",
      },
      {
        key: "api_password",
        label: "Chave de acesso à API (senha da API)",
        type: "password_toggle",
        note: "Token Bearer de acesso aos endpoints OpenAI, Claude e Gemini",
      },
      {
        key: "panel_password",
        label: "Senha do painel web",
        type: "password_toggle",
        note: "Senha usada para entrar neste painel",
      },
    ],
  },
  {
    category: "security",
    title: "Lista de permissões de IP",
    description: "Restrinja o acesso a endereços IP ou sub-redes CIDR confiáveis.",
    fields: [
      {
        key: "ip_whitelist_enabled",
        label: "Ativar lista de permissões de IP",
        type: "bool",
        note: "Quando ativada, os IPs que não estiverem na lista serão bloqueados (HTTP 403)",
      },
      {
        key: "ip_whitelist",
        label: "Endereços IP / CIDR permitidos",
        type: "textarea",
        showIf: (cfg) => !!cfg.ip_whitelist_enabled,
        note: "Informe um IP ou CIDR por linha (IPv4 e IPv6). Exemplos: 127.0.0.1 ou 192.168.1.0/24",
        placeholder: "127.0.0.1\n192.168.1.0/24\n::1",
      },
    ],
  },
  {
    category: "security",
    title: "Filtro de palavras sensíveis",
    description: "Impeça que determinadas palavras ou expressões acionem restrições do serviço upstream.",
    fields: [
      {
        key: "sensitive_words_enabled",
        label: "Ativar filtro de palavras sensíveis",
        type: "bool",
        note: "Filtra palavras sensíveis no conteúdo da pergunta antes de encaminhá-la",
      },
      {
        key: "sensitive_words",
        label: "Lista de palavras sensíveis",
        type: "textarea",
        showIf: (cfg) => !!cfg.sensitive_words_enabled,
        note: "Informe uma palavra ou expressão por linha (sem diferenciar maiúsculas de minúsculas)",
        placeholder: "palavra1\npalavra2",
      },
    ],
  },
  {
    category: "routing",
    title: "Método de seleção de credenciais (balanceamento de carga)",
    description: "Defina como selecionar a conta Google Antigravity para cada solicitação recebida.",
    fields: [
      {
        key: "credential_select_mode",
        label: "Estratégia de rotação de contas",
        type: "select",
        note: "Escolha como distribuir a carga entre as contas Google cadastradas",
        options: [
          { value: "cache", label: "Correspondência por hash de cache (recomendado)" },
          { value: "random", label: "Distribuição aleatória equilibrada" },
          { value: "sticky", label: "Manter a mesma conta (modo persistente)" },
        ],
        descriptions: {
          cache: "Hash de cache: associa sessões de conversa à mesma credencial para aproveitar o cache de prompts do Google, economizando tokens e acelerando as respostas.",
          random: "Distribuição aleatória: seleciona uma conta ativa a cada solicitação para dividir a carga entre todas as contas.",
          sticky: "Modo persistente: mantém todas as solicitações em uma única conta até que ela entre em período de espera (429) ou seja desativada.",
        },
      },
    ],
  },
  {
    category: "routing",
    title: "Conexão de proxy e diretório de credenciais",
    description: "Configure a rota de saída (proxy) e o local de armazenamento das contas.",
    fields: [
      {
        key: "credentials_dir",
        label: "Diretório dos arquivos de credenciais",
        type: "text",
        note: "Pasta no servidor onde são armazenados os arquivos JSON das contas",
      },
      {
        key: "proxy",
        label: "Proxy de saída",
        type: "text",
        note: "Aceita http/https/socks5/socks5h. Deixe em branco se o servidor tiver conexão direta com a internet.",
        placeholder: "http://user:pass@proxy:port ou socks5h://127.0.0.1:1080",
      },
    ],
  },
  {
    category: "routing",
    title: "Configuração dos endpoints upstream do Google",
    description: "Endereços dos serviços Google APIs e Antigravity.",
    hasRestoreButton: true,
    fields: [
      {
        key: "oauth_proxy_url",
        label: "Endpoint do Google OAuth2",
        type: "text",
        note: "URL para gerar e renovar tokens de acesso",
      },
      {
        key: "googleapis_proxy_url",
        label: "Endpoint do Google APIs",
        type: "text",
        note: "URL do serviço upstream Google APIs",
      },
      {
        key: "antigravity_api_url",
        label: "Endpoint da API Antigravity",
        type: "text",
        note: "URL do serviço Cloud Code / Antigravity",
      },
    ],
  },
  {
    category: "models",
    title: "Mapeamento de nomes de modelos (reescrita de modelos)",
    description: "Redirecione ou renomeie modelos solicitados pelo cliente para modelos upstream disponíveis.",
    fields: [
      {
        key: "model_rewrite_enabled",
        label: "Ativar mapeamento de nomes de modelos",
        type: "bool",
        note: "Mapeia o modelo solicitado pelo cliente (por exemplo, gpt-4o) para um modelo upstream (por exemplo, gemini-3.8-flash-high)",
      },
      {
        key: "model_rewrite_rules",
        label: "Regras de mapeamento por expressão regular",
        type: "rules",
        showIf: (cfg) => !!cfg.model_rewrite_enabled,
        note: "Formato: expressão regular a corresponder → modelo upstream de destino",
      },
    ],
  },
  {
    category: "models",
    title: "Comportamento das respostas e prevenção de cortes",
    description: "Configure o processamento de tokens de raciocínio e a continuação de respostas longas.",
    fields: [
      {
        key: "return_thoughts_to_frontend",
        label: "Enviar raciocínio (thinking) ao cliente",
        type: "bool",
        note: "Quando ativado, o processo interno de raciocínio do modelo será incluído na resposta",
      },
      {
        key: "anti_truncation_max_attempts",
        label: "Máximo de tentativas para continuar a resposta",
        type: "number",
        note: "Número máximo de tentativas automáticas para continuar respostas cortadas pelo limite de tokens (1–10)",
      },
    ],
  },
  {
    category: "stability",
    title: "Novas tentativas automáticas (HTTP 429)",
    description: "Tratamento automático ao atingir o limite de solicitações do Google.",
    fields: [
      {
        key: "retry_429_enabled",
        label: "Ativar novas tentativas automáticas para HTTP 429",
        type: "bool",
        note: "Repete automaticamente a solicitação quando o limite de requisições é atingido",
      },
      {
        key: "retry_429_max_retries",
        label: "Número máximo de tentativas",
        type: "number",
        note: "Número máximo de novas tentativas antes de retornar um erro ao cliente (1–10)",
      },
      {
        key: "retry_429_interval",
        label: "Intervalo entre tentativas (segundos)",
        type: "number",
        note: "Tempo de espera antes de tentar a próxima conta (0 para tentar imediatamente)",
      },
    ],
  },
  {
    category: "stability",
    title: "Desativação automática de contas",
    description: "Proteja a rotação contra contas inválidas ou bloqueadas.",
    fields: [
      {
        key: "auto_ban_enabled",
        label: "Ativar desativação automática",
        type: "bool",
        note: "Desativa automaticamente uma credencial se ela continuar retornando códigos de erro críticos",
      },
      {
        key: "auto_ban_error_codes",
        label: "Códigos de status que acionam a desativação automática",
        type: "text",
        note: "Informe um array JSON de códigos de erro. Exemplo: [403, 400]",
      },
    ],
  },
  {
    category: "logs",
    title: "Histórico e depuração",
    description: "Monitore o uso de tokens, o tempo de resposta e o conteúdo das solicitações para auditoria.",
    fields: [
      {
        key: "usage_log_enabled",
        label: "Registrar histórico de solicitações (registros de uso)",
        type: "bool",
        note: "Registra data e hora, nome do modelo, quantidade de tokens e duração no banco de dados SQLite",
      },
      {
        key: "request_log_enabled",
        label: "Registrar detalhes do corpo da solicitação em caso de erro",
        type: "bool",
        note: "Útil para investigar e depurar falhas em chamadas à API",
      },
      {
        key: "request_log_error_codes",
        label: "Códigos de status detalhados nos registros",
        type: "csv_numbers",
        showIf: (cfg) => !!cfg.request_log_enabled,
        note: "Separe os códigos de status HTTP por vírgula (exemplo: 400, 429)",
        placeholder: "400, 429",
      },
    ],
  },
];

export default function Config() {
  const [config, setConfig] = useState({});
  const [envLocked, setEnvLocked] = useState([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState(null);
  const [activeCategory, setActiveCategory] = useState("all");
  const [searchQuery, setSearchQuery] = useState("");
  const [showPasswords, setShowPasswords] = useState({});
  const [copiedKey, setCopiedKey] = useState(null);

  useEffect(() => {
    loadConfig();
  }, []);

  const loadConfig = async ({ silent = false } = {}) => {
    setLoading(true);
    try {
      const res = await api.get("/config/get");
      setConfig(res.data.config || {});
      setEnvLocked(res.data.env_locked || []);
      if (!silent) setMessage(null);
    } catch (err) {
      setMessage({
        type: "error",
        text: err.response?.data?.detail || "Falha ao carregar as configurações do servidor",
      });
    } finally {
      setLoading(false);
    }
  };

  const saveConfig = async () => {
    setSaving(true);
    try {
      const res = await api.post("/config/save", { config });
      setMessage({
        type: "success",
        text: res.data.message || "Configurações atualizadas e salvas com sucesso",
      });
      await loadConfig({ silent: true });
    } catch (err) {
      setMessage({
        type: "error",
        text: err.response?.data?.detail || "Falha ao salvar as alterações nas configurações",
      });
    } finally {
      setSaving(false);
    }
  };

  const setField = (key, value) => {
    setConfig((prev) => ({ ...prev, [key]: value }));
  };

  const togglePasswordVisibility = (key) => {
    setShowPasswords((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  const copyValue = (text, key) => {
    navigator.clipboard.writeText(String(text || ""));
    setCopiedKey(key);
    setTimeout(() => setCopiedKey(null), 2000);
  };

  const OFFICIAL_ENDPOINTS = {
    oauth_proxy_url: "https://oauth2.googleapis.com",
    googleapis_proxy_url: "https://www.googleapis.com",
    antigravity_api_url: "https://daily-cloudcode-pa.googleapis.com",
  };

  const restoreOfficialUrls = () => {
    setConfig((prev) => {
      const next = { ...prev };
      for (const [key, url] of Object.entries(OFFICIAL_ENDPOINTS)) {
        if (!envLocked.includes(key)) next[key] = url;
      }
      return next;
    });
  };

  // Filtra os grupos por categoria ativa e termo de busca
  const filteredGroups = useMemo(() => {
    let groups = CONFIG_GROUPS;
    if (activeCategory !== "all") {
      groups = groups.filter((g) => g.category === activeCategory);
    }
    if (searchQuery.trim()) {
      const q = searchQuery.toLowerCase();
      groups = groups
        .map((g) => {
          const matchedFields = g.fields.filter(
            (f) =>
              f.label.toLowerCase().includes(q) ||
              f.key.toLowerCase().includes(q) ||
              (f.note && f.note.toLowerCase().includes(q))
          );
          if (
            g.title.toLowerCase().includes(q) ||
            g.description?.toLowerCase().includes(q) ||
            matchedFields.length > 0
          ) {
            return { ...g, fields: matchedFields.length > 0 ? matchedFields : g.fields };
          }
          return null;
        })
        .filter(Boolean);
    }
    return groups;
  }, [activeCategory, searchQuery]);

  const renderField = (field) => {
    const isLocked = envLocked.includes(field.key);
    const value = config[field.key] ?? "";

    if (isLocked) {
      return (
        <div className="flex items-center gap-2 text-xs text-amber-400 bg-amber-500/10 border border-amber-500/20 rounded-xl px-3.5 py-2.5">
          <Lock size={14} className="shrink-0" />
          <span>Este valor está bloqueado por uma variável de ambiente (.env / sistema operacional).</span>
        </div>
      );
    }

    if (field.type === "bool") {
      return (
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={() => setField(field.key, !value)}
            className={`relative w-12 h-6 rounded-full transition-colors focus:outline-none ${
              value ? "bg-purple-600 shadow-sm shadow-purple-600/50" : "bg-dark-700"
            }`}
          >
            <span
              className={`absolute top-0.5 left-0.5 w-5 h-5 bg-white rounded-full transition-transform shadow-md ${
                value ? "translate-x-6" : ""
              }`}
            />
          </button>
          <span
            className={`text-xs font-semibold px-2.5 py-1 rounded-full border ${
              value
                ? "bg-purple-500/15 text-purple-300 border-purple-500/30"
                : "bg-dark-800 text-gray-500 border-dark-600"
            }`}
          >
            {value ? "Ativado" : "Desativado"}
          </span>
        </div>
      );
    }

    if (field.type === "password_toggle") {
      const isVisible = !!showPasswords[field.key];
      return (
        <div className="flex items-center gap-2 max-w-lg">
          <div className="relative flex-1">
            <input
              type={isVisible ? "text" : "password"}
              value={value}
              onChange={(e) => setField(field.key, e.target.value)}
              className="w-full px-3.5 py-2.5 bg-dark-900 border border-dark-600 rounded-xl text-sm font-mono text-purple-300 focus:outline-none focus:border-purple-500 pr-10"
            />
            <button
              type="button"
              onClick={() => togglePasswordVisibility(field.key)}
              className="absolute right-3 top-1/2 -translate-y-1/2 text-gray-400 hover:text-white"
            >
              {isVisible ? <EyeOff size={15} /> : <Eye size={15} />}
            </button>
          </div>
          <button
            type="button"
            onClick={() => copyValue(value, field.key)}
            className="btn btn-secondary px-3 py-2.5 text-xs shrink-0"
            title="Copiar valor"
          >
            {copiedKey === field.key ? <Check size={14} className="text-emerald-400" /> : <Copy size={14} />}
          </button>
        </div>
      );
    }

    if (field.type === "select") {
      const current = field.options.find((o) => o.value === value) || field.options[0];
      return (
        <div className="space-y-2.5 max-w-xl">
          <Select
            value={current?.value ?? ""}
            onChange={(v) => setField(field.key, v)}
            options={field.options}
            className="w-full"
          />
          {field.descriptions && current && (
            <div className="bg-dark-900/90 border border-purple-500/20 rounded-xl p-3.5 text-xs text-purple-200 leading-relaxed shadow-sm">
              <span className="font-semibold text-purple-300 mr-1.5">Explicação:</span>
              {field.descriptions[current.value]}
            </div>
          )}
        </div>
      );
    }

    if (field.type === "csv_numbers") {
      return (
        <div className="max-w-lg">
          <CsvNumbersField
            value={value}
            onChange={(v) => setField(field.key, v)}
            placeholder={field.placeholder}
          />
        </div>
      );
    }

    if (field.type === "rules") {
      const rules = Array.isArray(value)
        ? value.map((r) => (Array.isArray(r) ? [String(r[0] ?? ""), String(r[1] ?? "")] : ["", ""]))
        : [];
      const updateRule = (idx, col, val) => {
        const next = rules.map((r) => [...r]);
        next[idx][col] = val;
        setField(field.key, next);
      };
      const removeRule = (idx) => {
        setField(field.key, rules.filter((_, i) => i !== idx));
      };
      const addRule = () => {
        setField(field.key, [...rules, ["", ""]]);
      };
      return (
        <div className="space-y-3">
          {rules.length === 0 && (
            <div className="text-xs text-gray-500 bg-dark-900 border border-dark-700 rounded-xl px-4 py-3">
              Ainda não há regras de mapeamento. Clique no botão abaixo para adicionar um mapeamento de nome de modelo personalizado.
            </div>
          )}
          {rules.map((rule, idx) => (
            <div key={idx} className="flex items-center gap-2">
              <input
                type="text"
                value={rule[0]}
                onChange={(e) => updateRule(idx, 0, e.target.value)}
                placeholder="Padrão regex do cliente (ex.: ^gpt-4o$)"
                className="flex-1 min-w-0 px-3.5 py-2 bg-dark-900 border border-dark-600 rounded-xl text-xs text-white placeholder-gray-500 font-mono"
              />
              <span className="text-purple-400 text-sm shrink-0 font-bold">→</span>
              <input
                type="text"
                value={rule[1]}
                onChange={(e) => updateRule(idx, 1, e.target.value)}
                placeholder="Modelo de destino (ex.: gemini-3.8-flash-high)"
                className="flex-1 min-w-0 px-3.5 py-2 bg-dark-900 border border-dark-600 rounded-xl text-xs text-white placeholder-gray-500 font-mono"
              />
              <button
                type="button"
                onClick={() => removeRule(idx)}
                className="shrink-0 p-2 text-gray-500 hover:text-red-400 transition-colors"
                title="Remover esta regra"
              >
                <Trash2 size={16} />
              </button>
            </div>
          ))}
          <button
            type="button"
            onClick={addRule}
            className="btn btn-secondary text-xs px-3.5 py-2 flex items-center gap-1.5"
          >
            <Plus size={14} />
            Adicionar regra de mapeamento
          </button>
        </div>
      );
    }

    if (field.type === "textarea") {
      return (
        <LinesField
          value={value}
          onChange={(v) => setField(field.key, v)}
          placeholder={field.placeholder}
        />
      );
    }

    return (
      <input
        type={field.type}
        value={value}
        onChange={(e) =>
          setField(
            field.key,
            field.type === "number" ? Number(e.target.value) : e.target.value
          )
        }
        placeholder={field.placeholder}
        className="w-full max-w-lg px-3.5 py-2.5 bg-dark-900 border border-dark-600 rounded-xl text-sm text-white placeholder-gray-500 focus:outline-none focus:border-purple-500 transition-colors"
      />
    );
  };

  return (
    <div className="space-y-6">
      {/* Header Sticky Action Bar */}
      <div className="sticky top-[73px] z-20 bg-dark-900/95 backdrop-blur-md border border-dark-700/80 rounded-2xl p-4 shadow-xl">
        <div className="flex flex-col sm:flex-row items-center justify-between gap-3">
          <div className="flex items-center gap-2.5 w-full sm:w-auto">
            <div className="p-2 rounded-xl bg-purple-600/20 text-purple-400 border border-purple-500/30">
              <Sliders size={18} />
            </div>
            <div>
              <h2 className="text-base font-bold text-white tracking-tight">Configurações do gateway</h2>
              <p className="text-xs text-gray-400">Configuração de rede, segurança, rotação de contas e comportamento dos modelos</p>
            </div>
          </div>

          <div className="flex items-center gap-2 w-full sm:w-auto justify-end">
            <button
              onClick={() => loadConfig()}
              disabled={loading || saving}
              className="btn btn-secondary text-xs sm:text-sm px-3.5 py-2 flex items-center gap-1.5"
            >
              <RefreshCw size={14} className={loading ? "animate-spin" : ""} />
              Atualizar
            </button>
            <button
              onClick={saveConfig}
              disabled={saving || loading}
              className="btn btn-primary text-xs sm:text-sm px-4 py-2 flex items-center gap-1.5 shadow-lg shadow-purple-600/20"
            >
              {saving ? <Loader2 size={15} className="animate-spin" /> : <Save size={15} />}
              {saving ? "Salvando..." : "Salvar alterações"}
            </button>
          </div>
        </div>

        {/* Linha de categorias e busca */}
        <div className="flex flex-col md:flex-row items-center justify-between gap-3 mt-4 pt-3 border-t border-dark-700/60">
          <div className="flex items-center gap-1.5 overflow-x-auto w-full md:w-auto pb-1">
            {CATEGORIES.map((cat) => {
              const Icon = cat.icon;
              const isActive = activeCategory === cat.id;
              return (
                <button
                  key={cat.id}
                  onClick={() => setActiveCategory(cat.id)}
                  className={`px-3 py-1.5 rounded-lg text-xs font-medium flex items-center gap-1.5 whitespace-nowrap transition-all ${
                    isActive
                      ? "bg-purple-600 text-white shadow-sm"
                      : "bg-dark-800 text-gray-400 hover:text-white hover:bg-dark-700"
                  }`}
                >
                  <Icon size={13} />
                  {cat.label}
                </button>
              );
            })}
          </div>

          <div className="relative w-full md:w-64">
            <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-gray-500" />
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Buscar configurações..."
              className="w-full pl-8 pr-3 py-1.5 bg-dark-800 border border-dark-600 rounded-lg text-xs text-white placeholder-gray-500 focus:outline-none focus:border-purple-500"
            />
          </div>
        </div>
      </div>

      {/* Modal Notifikasi */}
      {message && (
        <Modal
          type={message.type}
          title={message.type === "success" ? "Salvo com sucesso" : "Falha ao atualizar"}
          onClose={() => setMessage(null)}
        >
          <span className="whitespace-pre-wrap break-all text-sm">{message.text}</span>
        </Modal>
      )}

      {loading ? (
        <div className="flex flex-col items-center justify-center py-20 text-gray-400 gap-3">
          <Loader2 className="animate-spin text-purple-500" size={32} />
          <p className="text-sm">Carregando configurações do banco de dados...</p>
        </div>
      ) : (
        <div className="space-y-6">
          {filteredGroups.length === 0 ? (
            <div className="card text-center py-12 text-gray-400 space-y-2">
              <Filter size={28} className="mx-auto text-gray-600" />
              <p className="text-sm">Nenhuma configuração corresponde à palavra-chave "{searchQuery}".</p>
              <button
                onClick={() => {
                  setSearchQuery("");
                  setActiveCategory("all");
                }}
                className="text-xs text-purple-400 hover:underline pt-1"
              >
                Limpar filtros de busca
              </button>
            </div>
          ) : (
            filteredGroups.map((group) => (
              <div key={group.title} className="card p-6 space-y-5">
                <div className="flex flex-col sm:flex-row sm:items-center justify-between pb-4 border-b border-dark-700 gap-2">
                  <div>
                    <h3 className="text-base font-bold text-white tracking-tight">{group.title}</h3>
                    {group.description && (
                      <p className="text-xs text-gray-400 mt-0.5">{group.description}</p>
                    )}
                  </div>

                  {group.hasRestoreButton && (
                    <button
                      type="button"
                      onClick={restoreOfficialUrls}
                      className="btn btn-secondary text-xs px-3 py-1.5 flex items-center gap-1.5 self-start"
                    >
                      <RefreshCw size={12} />
                      Restaurar endpoints oficiais
                    </button>
                  )}
                </div>

                <div className="space-y-5">
                  {group.fields
                    .filter((field) => !field.showIf || field.showIf(config))
                    .map((field) => (
                      <div key={field.key} className="space-y-1.5">
                        <label className="block text-xs font-semibold uppercase tracking-wider text-gray-300">
                          {field.label}
                        </label>
                        {renderField(field)}
                        {field.note && (
                          <p className="text-[11px] text-gray-500 leading-normal">{field.note}</p>
                        )}
                      </div>
                    ))}
                </div>
              </div>
            ))
          )}
        </div>
      )}
    </div>
  );
}
