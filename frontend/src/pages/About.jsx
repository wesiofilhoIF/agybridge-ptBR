import { ExternalLink, Github, Info, RefreshCw, Zap } from "lucide-react";
import Logo from "../components/Logo";
import { getBasePath } from "../basePath.js";

export default function About({ version, onCheckUpdate, checkingUpdate }) {
  const apiBase = `${window.location.origin}${getBasePath()}`;
  const apiEndpoints = [
    { label: "Formato OpenAI", value: `${apiBase}v1/chat/completions` },
    { label: "Formato Gemini", value: `${apiBase}v1beta/models` },
    { label: "Formato Claude", value: `${apiBase}v1/messages` },
  ];

  const copyText = (text) => {
    navigator.clipboard.writeText(text);
  };

  return (
    <div className="space-y-6">
      {/* Endpoint API */}
      <div className="card p-4 sm:p-6">
        <h3 className="text-sm font-medium text-gray-400 mb-3 flex items-center gap-2">
          <Zap size={16} className="text-amber-400" />
          Endpoint da API (clique no link para copiar)
        </h3>
        <div className="space-y-2">
          {apiEndpoints.map((ep) => (
            <div key={ep.label} className="flex flex-col sm:flex-row sm:items-center gap-1 sm:gap-3 text-sm">
              <span className="text-gray-500 sm:w-28 flex-shrink-0">{ep.label}</span>
              <code
                className="bg-dark-800 border border-dark-600 rounded px-2 py-1 text-xs text-gray-300 cursor-pointer hover:text-white break-all"
                onClick={() => copyText(ep.value)}
              >
                {ep.value}
              </code>
            </div>
          ))}
        </div>
      </div>

      {/* Visão geral do projeto */}
      <div className="card">
        <div className="flex items-center gap-3 mb-4">
          <div className="inline-flex items-center justify-center w-12 h-12 rounded-2xl bg-purple-600/15 border border-purple-500/20 shadow-md">
            <Logo size={30} />
          </div>
          <div>
            <h2 className="text-2xl font-bold text-white tracking-tight">AGYBridge</h2>
            <p className="text-gray-400 text-sm">
              {version?.version ? `Versão: ${version.version}` : "Serviço de proxy de API"}
            </p>
          </div>
        </div>
        <p className="text-gray-400 text-sm leading-relaxed">
          Proxy de alto desempenho que conecta o Google Antigravity às interfaces padrão da OpenAI,
          Gemini e Anthropic Claude. Conta com gerenciamento de múltiplas contas, balanceamento de carga
          automático, proteção contra limites de requisição com período de espera e monitoramento do uso
          da cota em tempo real.
        </p>
        <div className="flex flex-wrap items-center gap-4 mt-4">
          <button
            onClick={onCheckUpdate}
            disabled={checkingUpdate}
            className="text-blue-400 hover:text-blue-300 text-sm flex items-center gap-1.5 disabled:opacity-50"
          >
            {checkingUpdate ? (
              <Info size={14} className="animate-pulse" />
            ) : (
              <RefreshCw size={14} />
            )}
            {checkingUpdate ? "Verificando..." : "Verificar atualizações"}
          </button>
          {version?.check_update && version?.has_update && (
            <span className="text-emerald-400 text-sm flex items-center gap-1.5">
              <Info size={14} />
              Nova versão disponível: {version.latest_version}
            </span>
          )}
          {version?.check_update && version?.has_update === false && (
            <span className="text-gray-400 text-sm flex items-center gap-1.5">
              <Info size={14} />
              O sistema está atualizado
            </span>
          )}
        </div>
      </div>

      {/* Principais recursos */}
      <div className="card">
        <h3 className="text-lg font-semibold text-blue-400 mb-4">✨ Recursos em destaque</h3>
        <div className="grid md:grid-cols-2 gap-4 text-sm">
          <div className="space-y-3">
            <div className="text-gray-300">
              <span className="text-amber-400">⚡</span>{" "}
              <strong>Compatibilidade com vários formatos:</strong> compatível com os formatos da OpenAI, Gemini e Claude.
            </div>
            <div className="text-gray-300">
              <span className="text-cyan-400">🔄</span>{" "}
              <strong>Rotação inteligente:</strong> balanceamento automático de carga com isolamento de contas que atingem o limite.
            </div>
            <div className="text-gray-300">
              <span className="text-emerald-400">🛡️</span>{" "}
              <strong>Proteção automática:</strong> detecta erros críticos e desativa credenciais com problemas.
            </div>
            <div className="text-gray-300">
              <span className="text-purple-400">❄️</span>{" "}
              <strong>Período de espera por modelo:</strong> trata erros 429 separadamente para cada família de modelos.
            </div>
          </div>
          <div className="space-y-3">
            <div className="text-gray-300">
              <span className="text-red-400">✂️</span>{" "}
              <strong>Proteção contra respostas truncadas:</strong> evita que respostas longas sejam interrompidas no meio.
            </div>
            <div className="text-gray-300">
              <span className="text-emerald-400">📊</span>{" "}
              <strong>Registros e métricas em tempo real:</strong> acompanhamento de tokens, latência e histórico completo de chamadas à API.
            </div>
            <div className="text-gray-300">
              <span className="text-gray-400">📱</span>{" "}
              <strong>Design responsivo:</strong> visualização otimizada para computadores e dispositivos móveis.
            </div>
          </div>
        </div>
      </div>

      {/* Informações do sistema */}
      {version && (
        <div className="card">
          <h3 className="text-base font-semibold text-gray-300 mb-3">Informações do sistema</h3>
          <div className="grid grid-cols-2 gap-3 text-sm">
            <div className="text-gray-500">
              Versão atual: <span className="text-gray-300">{version.version || "-"}</span>
            </div>
            <div className="text-gray-500">
              Hash do commit: <span className="text-gray-300">{version.full_hash || "-"}</span>
            </div>
            <div className="text-gray-500">
              Status da compilação: <span className="text-gray-300">{version.message || "-"}</span>
            </div>
            <div className="text-gray-500">
              Data de lançamento: <span className="text-gray-300">{version.date || "-"}</span>
            </div>
          </div>
        </div>
      )}

      {/* Atribuição */}
      <div className="text-center text-xs text-gray-500/80 pt-2 pb-4">
        <span>AGYBridge • derivado de </span>
        <a
          href="https://github.com/su-kaka/agy2api"
          target="_blank"
          rel="noopener noreferrer"
          className="text-gray-400 hover:text-gray-300 underline inline-flex items-center gap-0.5"
        >
          agy2api <ExternalLink size={10} />
        </a>
        <span> com modernizações e melhorias de desempenho • Licença MIT</span>
      </div>
    </div>
  );
}
