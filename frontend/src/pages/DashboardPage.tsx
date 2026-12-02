import { useState } from "react";
import { Link } from "react-router-dom";
import { Navbar } from "../components/layout/Navbar";
import { Footer } from "../components/layout/Footer";
import { RepoSelector } from "../components/dashboard/RepoSelector";
import { HistorySidebar } from "../components/dashboard/HistorySidebar";
import { AnalysisView } from "../components/dashboard/AnalysisView";
import { useAuth } from "../contexts/AuthProvider";
import { AnalysisService } from "../services/api";
import type { AnalysisResult } from "../types";
import { AlertCircle } from "lucide-react";
import { motion } from "framer-motion";

export function DashboardPage() {
  const { user } = useAuth();
  const [historyRefreshTrigger, setHistoryRefreshTrigger] = useState(0);
  const [isLoading, setIsLoading] = useState(false);
  const [result, setResult] = useState<AnalysisResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [rateLimited, setRateLimited] = useState(false);
  const [isSidebarOpen, setIsSidebarOpen] = useState(true);

  const handleAnalyze = async (url: string, token?: string) => {
    setIsLoading(true);
    setError(null);
    setRateLimited(false);
    try {
      // Check health first (optional but good for UX)
      const isHealthy = await AnalysisService.checkHealth();
      if (!isHealthy) {
        throw new Error("Backend API is unreachable. Please ensure the server is running.");
      }

      const data = await AnalysisService.analyzeRepo({ repo_url: url, github_token: token });

      if (data.success) {
        setResult(data);
        setIsSidebarOpen(false);
        if (user) {
          setHistoryRefreshTrigger((prev) => prev + 1);
        }
      } else {
        throw new Error(data.message || "Analysis failed unexpectedly.");
      }
    } catch (err: any) {
      console.error(err);
      const status = err.response?.status;
      const errorCode = err.response?.data?.error_code;
      const backendMessage = err.response?.data?.detail;
      if (
        errorCode === "provider_unavailable" ||
        errorCode === "analysis_timeout" ||
        err.code === "ECONNABORTED"
      ) {
        setError(
          "The AI provider is unavailable or out of credit. Try again later."
        );
      } else if (status === 429) {
        const isInFlight =
          typeof backendMessage === "string" &&
          backendMessage.toLowerCase().includes("already have an analysis in progress");
        setRateLimited(!isInFlight);
        setError(
          backendMessage ||
            (isInFlight
              ? "An analysis is already running. Please wait for it to finish."
              : "Daily analysis limit reached. Try the live guest demo while your quota resets.")
        );
      } else {
        setError(backendMessage || err.message || "An error occurred during analysis.");
      }
    } finally {
      setIsLoading(false);
    }
  };

  const handleHistorySelect = (historyResult: AnalysisResult) => {
    setResult(historyResult);
    setError(null);
    setIsSidebarOpen(false);
  };

  return (
    <div className="bg-black text-white flex flex-col h-screen overflow-hidden">
      <Navbar />

      <div className="flex-grow flex pt-[72px] h-full">
        {user && (
          <HistorySidebar
            onSelect={handleHistorySelect}
            refreshTrigger={historyRefreshTrigger}
            isOpen={isSidebarOpen}
            onToggle={() => setIsSidebarOpen(!isSidebarOpen)}
          />
        )}
        <main className="flex-1 overflow-y-auto px-6 py-12 relative z-10 scrollbar-thin">
          <motion.div
            initial={{ opacity: 0, y: 20 }}
            animate={{ opacity: 1, y: 0 }}
            className="mb-12 text-center"
          >
            <h1 className="text-4xl font-clash font-bold mb-4">Repository Intelligence</h1>
            <p className="text-zinc-400">Generate deep technical and executive insights in minutes.</p>
          </motion.div>

          {error && (
            <motion.div
              initial={{ opacity: 0, y: -10 }}
              animate={{ opacity: 1, y: 0 }}
              className="max-w-2xl mx-auto mb-8 p-4 bg-red-500/10 border border-red-500/20 rounded-xl flex flex-wrap items-center justify-between gap-3 text-red-200"
            >
              <div className="flex items-center gap-3 min-w-0">
                <AlertCircle className="w-5 h-5 flex-shrink-0" />
                <p className="text-sm">{error}</p>
              </div>
              {rateLimited && (
                <Link
                  to="/demo"
                  className="text-xs font-medium bg-indigo-600 hover:bg-indigo-500 text-white px-3.5 py-2 rounded-lg transition-colors shrink-0"
                >
                  Try Live Demo
                </Link>
              )}
            </motion.div>
          )}

          {!result ? (
            <div className="flex gap-8 justify-center">
              {/* Repo Selector */}
              <div className="flex-1 min-w-0 max-w-2xl mx-auto">
                <RepoSelector onAnalyze={handleAnalyze} isLoading={isLoading} />
              </div>
            </div>
          ) : (
            <div className="space-y-6">
              <button
                onClick={() => {
                  setResult(null);
                  setIsSidebarOpen(true);
                }}
                className="text-sm text-zinc-400 hover:text-white transition-colors mb-4"
              >
                ← Analyze another repository
              </button>
              <AnalysisView result={result} />
            </div>
          )}
        </main>

        {/* Decorative Background */}
        <div className="fixed top-0 left-0 right-0 h-screen overflow-hidden pointer-events-none z-0">
          <div className="absolute top-[-10%] right-[-5%] w-[500px] h-[500px] bg-indigo-600/10 rounded-full blur-[100px]" />
          <div className="absolute bottom-[-10%] left-[-5%] w-[500px] h-[500px] bg-cyan-600/10 rounded-full blur-[100px]" />
        </div>

      </div>
      <Footer />
    </div>
  );
}
