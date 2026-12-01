import { Github } from "lucide-react";
import { Link } from "react-router-dom";
import { NeutrinoLogo } from "../ui/NeutrinoLogo";

export function Footer() {
  return (
    <footer className="bg-black border-t border-white/10 py-12">
      <div className="container mx-auto px-6">
        <div className="flex flex-col md:flex-row justify-between items-center gap-6">
          <Link to="/" className="flex items-center gap-2.5">
            <NeutrinoLogo size={28} animate={false} />
            <span className="font-clash font-bold text-xl text-white">Neutrino</span>
          </Link>

          <div className="flex gap-8 text-zinc-300 text-sm">
            <Link to="/demo" className="hover:text-white transition-colors">
              Live Demo
            </Link>
            <Link to="/#how-it-works" className="hover:text-white transition-colors">
              How It Works
            </Link>
            <a
              href="https://github.com/AstralKS/NeutrinoM"
              target="_blank"
              rel="noopener noreferrer"
              className="hover:text-white transition-colors"
            >
              GitHub
            </a>
          </div>

          <div className="flex gap-4">
            <a
              href="https://github.com/AstralKS/NeutrinoM"
              target="_blank"
              rel="noopener noreferrer"
              aria-label="Neutrino GitHub Repository"
              className="text-zinc-300 hover:text-white transition-colors"
            >
              <Github className="w-5 h-5" />
            </a>
          </div>
        </div>
        <div className="mt-8 text-center text-zinc-400 text-xs">
          © {new Date().getFullYear()} Neutrino AI. All rights reserved.
        </div>
      </div>
    </footer>
  );
}
