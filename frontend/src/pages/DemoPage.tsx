import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { AlertCircle, ArrowRight, Loader2, Sparkles } from "lucide-react";
import { Navbar } from "../components/layout/Navbar";
import { Footer } from "../components/layout/Footer";
import { AnalysisView } from "../components/dashboard/AnalysisView";
import { GlassCard } from "../components/ui/GlassCard";
import { DemoService } from "../services/api";
import type { DemoSampleDetail, DemoSampleSummary } from "../types";

function formatDate(isoDate: string): string {
  const parsed = new Date(isoDate);
  if (Number.isNaN(parsed.getTime())) return isoDate;
  return parsed.toLocaleDateString("en-US", {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
}

export function DemoPage() {
  const { slug } = useParams<{ slug?: string }>();
  const navigate = useNavigate();

  const [samples, setSamples] = useState<DemoSampleSummary[]>([]);
  const [activeSample, setActiveSample] = useState<DemoSampleDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;

    async function loadDemo() {
      setLoading(true);
      setError(null);
      try {
        const list = await DemoService.listSamples();
        if (cancelled) return;
        setSamples(list);

        if (list.length === 0) {
          setError("No demo samples are currently available.");
          setActiveSample(null);
          return;
        }

        const targetSlug = slug || list[0].slug;
        const detail = await DemoService.getSample(targetSlug);
        if (cancelled) return;
        setActiveSample(detail);
      } catch (err: unknown) {
        if (cancelled) return;
        const msg =
          err instanceof Error ? err.message : "Failed to load demo sample.";
        setError(msg);
        setActiveSample(null);
      } finally {
        if (!cancelled) setLoading(false);
      }
    }

    loadDemo();
    return () => {
      cancelled = true;
    };
  }, [slug]);

  return (
    <div className="bg-black min-h-screen text-white flex flex-col">
      <Navbar />

      <main className="flex-1 container mx-auto px-6 pt-28 pb-16 relative z-10">
        {/* Slim Guest Demo Banner */}
        <div className="mb-6 rounded-xl border border-indigo-500/30 bg-indigo-500/10 px-4 py-3 flex flex-wrap items-center justify-between gap-3 text-sm">
          <div className="flex items-center gap-2 text-indigo-200">
            <Sparkles className="w-4 h-4 text-indigo-400 shrink-0" />
            <span>
              Guest Demo - pre-analyzed sample report generated on{" "}
              <strong className="text-white">
                {activeSample ? formatDate(activeSample.generated_at) : "..."}
              </strong>
              . Sign in to analyze your own repository.
            </span>
          </div>
          <Link
            to="/login"
            className="inline-flex items-center gap-1.5 font-medium text-white bg-indigo-600 hover:bg-indigo-500 px-3.5 py-1.5 rounded-lg transition-colors"
          >
            Sign in
            <ArrowRight className="w-3.5 h-3.5" />
          </Link>
        </div>

        {/* Sample Switcher */}
        {samples.length > 0 && (
          <div className="mb-8">
            <p className="text-xs font-mono uppercase tracking-wider text-zinc-400 mb-3">
              Pre-Analyzed Sample Repositories
            </p>
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
              {samples.map((item) => {
                const isSelected = activeSample?.slug === item.slug;
                return (
                  <button
                    key={item.slug}
                    onClick={() => navigate(`/demo/${item.slug}`)}
                    className={`text-left rounded-xl border p-4 transition-all ${
                      isSelected
                        ? "border-indigo-500/60 bg-indigo-500/10"
                        : "border-white/10 bg-zinc-900/60 hover:border-white/20"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2 mb-1">
                      <span className="font-semibold text-white truncate">
                        {item.repo_name}
                      </span>
                      {item.stats.overall_health_score !== undefined &&
                        item.stats.overall_health_score !== null && (
                          <span className="text-xs font-mono px-2 py-0.5 rounded-full bg-white/10 text-zinc-200 shrink-0">
                            {item.stats.overall_health_score}/100
                          </span>
                        )}
                    </div>
                    <p className="text-xs text-zinc-300 line-clamp-2 mb-3">
                      {item.description}
                    </p>
                    <div className="flex flex-wrap gap-1.5">
                      {item.primary_stack.map((tech) => (
                        <span
                          key={tech}
                          className="text-[11px] px-2 py-0.5 rounded bg-white/5 border border-white/10 text-zinc-300"
                        >
                          {tech}
                        </span>
                      ))}
                    </div>
                  </button>
                );
              })}
            </div>
          </div>
        )}

        {loading && (
          <GlassCard className="p-12 flex flex-col items-center justify-center gap-3">
            <Loader2 className="w-8 h-8 animate-spin text-indigo-400" />
            <p className="text-zinc-300 text-sm">Loading pre-analyzed demo report...</p>
          </GlassCard>
        )}

        {!loading && error && (
          <GlassCard className="p-6 border-red-500/30 bg-red-500/10 flex items-center gap-3 text-red-200">
            <AlertCircle className="w-5 h-5 shrink-0" />
            <p className="text-sm">{error}</p>
          </GlassCard>
        )}

        {!loading && !error && activeSample && (
          <AnalysisView
            result={activeSample}
            isDemo
            onSignInPrompt={() => navigate("/login")}
          />
        )}
      </main>

      <Footer />
    </div>
  );
}
