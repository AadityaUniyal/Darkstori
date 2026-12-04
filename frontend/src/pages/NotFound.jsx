import { Link } from 'react-router-dom';
import { motion, useReducedMotion } from 'framer-motion';
import { ArrowLeft } from 'lucide-react';

const EASE = [0.2, 0.9, 0.1, 1];

/** A missing page, printed like a "sold out" shelf sign. */
const NotFound = () => {
  const reduce = useReducedMotion();
  return (
    <div className="flex min-h-[70vh] items-center justify-center p-6">
      <div className="w-full max-w-xl border-t-2 border-foreground pt-6">
        <p className="eyebrow">Error · page not on the shelf</p>
        <motion.h1
          initial={reduce ? false : { opacity: 0, y: 16 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.45, ease: EASE }}
          className="mt-2 font-sign text-[clamp(7rem,22vw,13rem)] font-black uppercase leading-[0.8] text-foreground"
        >
          404
        </motion.h1>
        <p className="mt-6 max-w-md text-[15px] leading-relaxed text-muted-foreground">
          This address isn’t part of Darkstori. Tonight’s markdowns are in the queue.
        </p>
        <div className="mt-8 border-t border-dashed border-foreground/40 pt-5">
          <Link
            to="/decisions"
            className="inline-flex h-10 items-center gap-2 border border-foreground bg-foreground px-4 text-[13px] font-semibold text-background shadow-label-sm transition-all duration-150 hover:-translate-x-px hover:-translate-y-px hover:shadow-label focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background"
          >
            <ArrowLeft size={16} /> Back to the markdown queue
          </Link>
        </div>
      </div>
    </div>
  );
};

export default NotFound;
