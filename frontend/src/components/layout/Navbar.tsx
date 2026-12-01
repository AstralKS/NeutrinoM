import { useState } from "react";
import { Link } from "react-router-dom";
import { motion, useScroll, useMotionValueEvent } from "framer-motion";
import { Button } from "../ui/Button";
import { NeutrinoLogo } from "../ui/NeutrinoLogo";
import { Menu, X, LogOut, User } from "lucide-react";
import { cn } from "../../lib/utils";
import { useAuth } from "../../contexts/AuthProvider";
import { useNavigate } from "react-router-dom";

export function Navbar() {
  const [isScrolled, setIsScrolled] = useState(false);
  const navLinks = [
    { label: "Live Demo", to: "/demo", external: false },
    { label: "How It Works", to: "/#how-it-works", external: false },
    { label: "GitHub", to: "https://github.com/AstralKS/NeutrinoM", external: true },
  ];

  const [activeTab, setActiveTab] = useState("Live Demo");
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const { scrollY } = useScroll();
  const { user, loading, signOut } = useAuth();
  const navigate = useNavigate();

  useMotionValueEvent(scrollY, "change", (latest) => {
    setIsScrolled(latest > 50);
  });

  const handleSignOut = async () => {
    await signOut();
    navigate("/");
  };

  // Extract display name or email
  const displayName =
    user?.user_metadata?.full_name ||
    user?.user_metadata?.name ||
    user?.email?.split("@")[0] ||
    "User";

  const avatarUrl = user?.user_metadata?.avatar_url;

  return (
    <motion.nav
      className={cn(
        "fixed top-0 left-0 right-0 z-50 transition-all duration-300 border-b border-transparent",
        isScrolled ? "bg-black/50 backdrop-blur-xl border-white/5 py-4" : "bg-transparent py-6"
      )}
      initial={{ y: -100 }}
      animate={{ y: 0 }}
      transition={{ duration: 0.5 }}
    >
      <div className="container mx-auto px-6 flex items-center justify-between">
        {/* Logo */}
        <Link to="/" className="flex items-center gap-2.5 group">
          <NeutrinoLogo size={32} className="group-hover:drop-shadow-[0_0_12px_rgba(99,102,241,0.6)] transition-all" />
          <span className="font-clash font-bold text-xl tracking-wide text-white">Neutrino</span>
        </Link>

        {/* Desktop Nav */}
        <div className="hidden md:flex items-center gap-1 bg-white/5 backdrop-blur-md px-2 py-1.5 rounded-full border border-white/5">
          {navLinks.map((item) =>
            item.external ? (
              <a
                key={item.label}
                href={item.to}
                target="_blank"
                rel="noopener noreferrer"
                onClick={() => setActiveTab(item.label)}
                className={cn(
                  "px-4 py-1.5 rounded-full text-sm font-medium transition-all relative",
                  activeTab === item.label ? "text-white" : "text-zinc-300 hover:text-white"
                )}
              >
                <span className="relative z-10">{item.label}</span>
              </a>
            ) : (
              <Link
                key={item.label}
                to={item.to}
                onClick={() => setActiveTab(item.label)}
                className={cn(
                  "px-4 py-1.5 rounded-full text-sm font-medium transition-all relative",
                  activeTab === item.label ? "text-white" : "text-zinc-300 hover:text-white"
                )}
              >
                {activeTab === item.label && (
                  <motion.div
                    layoutId="activeTab"
                    className="absolute inset-0 bg-white/10 rounded-full"
                    transition={{ type: "spring", bounce: 0.2, duration: 0.6 }}
                  />
                )}
                <span className="relative z-10">{item.label}</span>
              </Link>
            )
          )}
        </div>

        {/* Right Actions */}
        <div className="hidden md:flex items-center gap-4">
          {!loading && user ? (
            <div className="flex items-center gap-3">
              <Link
                to="/dashboard"
                className="flex items-center gap-2 px-3 py-1.5 rounded-full bg-white/5 border border-white/10 hover:border-white/20 transition-all"
              >
                {avatarUrl ? (
                  <img src={avatarUrl} alt={displayName} className="w-6 h-6 rounded-full" />
                ) : (
                  <User className="w-4 h-4 text-zinc-400" />
                )}
                <span className="text-sm text-zinc-300 max-w-24 truncate">{displayName}</span>
              </Link>
              <button
                onClick={handleSignOut}
                className="text-zinc-400 hover:text-white transition-colors p-1.5 rounded-lg hover:bg-white/5"
                title="Sign out"
              >
                <LogOut className="w-4 h-4" />
              </button>
            </div>
          ) : (
            <>
              <Link to="/login" className="text-sm font-medium text-zinc-300 hover:text-white transition-colors">
                Sign in
              </Link>
              <Link to="/dashboard">
                <Button variant="primary" size="sm" className="rounded-full px-6">
                  Get Started
                </Button>
              </Link>
            </>
          )}
        </div>

        {/* Mobile Menu Toggle */}
        <button
          className="md:hidden text-zinc-300 hover:text-white"
          onClick={() => setMobileMenuOpen(!mobileMenuOpen)}
        >
          {mobileMenuOpen ? <X /> : <Menu />}
        </button>
      </div>

      {/* Mobile Menu */}
      {mobileMenuOpen && (
        <motion.div
          initial={{ opacity: 0, height: 0 }}
          animate={{ opacity: 1, height: "auto" }}
          exit={{ opacity: 0, height: 0 }}
          className="md:hidden bg-black/90 backdrop-blur-xl border-b border-white/10 overflow-hidden"
        >
          <div className="container mx-auto px-6 py-8 flex flex-col gap-6">
            {navLinks.map((item) =>
              item.external ? (
                <a
                  key={item.label}
                  href={item.to}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-lg font-medium text-zinc-300 hover:text-white"
                  onClick={() => setMobileMenuOpen(false)}
                >
                  {item.label}
                </a>
              ) : (
                <Link
                  key={item.label}
                  to={item.to}
                  className="text-lg font-medium text-zinc-300 hover:text-white"
                  onClick={() => setMobileMenuOpen(false)}
                >
                  {item.label}
                </Link>
              )
            )}
            <div className="h-px bg-white/10 w-full" />

            {!loading && user ? (
              <>
                <div className="flex items-center gap-3">
                  {avatarUrl ? (
                    <img src={avatarUrl} alt={displayName} className="w-8 h-8 rounded-full" />
                  ) : (
                    <User className="w-5 h-5 text-zinc-400" />
                  )}
                  <span className="text-zinc-300">{displayName}</span>
                </div>
                <Link to="/dashboard" className="w-full block" onClick={() => setMobileMenuOpen(false)}>
                  <Button variant="primary" className="w-full">
                    Dashboard
                  </Button>
                </Link>
                <button onClick={handleSignOut} className="text-sm text-zinc-500 hover:text-white flex items-center gap-2">
                  <LogOut className="w-4 h-4" />
                  Sign out
                </button>
              </>
            ) : (
              <>
                <Link to="/login" className="text-lg font-medium text-zinc-300 hover:text-white" onClick={() => setMobileMenuOpen(false)}>
                  Sign in
                </Link>
                <Link to="/dashboard" className="w-full block" onClick={() => setMobileMenuOpen(false)}>
                  <Button variant="primary" className="w-full">
                    Get Started
                  </Button>
                </Link>
              </>
            )}
          </div>
        </motion.div>
      )}
    </motion.nav>
  );
}
