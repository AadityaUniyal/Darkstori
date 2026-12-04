import { MapPin, ChevronDown } from 'lucide-react';
import { useCity } from '../context/CityContext';

/** The city filter in the top bar: the distinct cities of this workspace's stores. */
export default function CitySelector() {
  const { selectedCity, setSelectedCity, cities, citiesError } = useCity();

  return (
    <label className="relative flex h-9 items-center gap-1.5 border border-foreground/20 pl-2.5 pr-2 transition-colors hover:border-foreground">
      <MapPin size={13} strokeWidth={1.75} className="shrink-0 text-foreground" aria-hidden />
      <span className="sr-only">City</span>
      <select
        value={selectedCity}
        onChange={(e) => setSelectedCity(e.target.value)}
        className="max-w-[124px] cursor-pointer appearance-none bg-transparent pr-4 font-mono text-[11px] font-medium uppercase tracking-[0.1em] text-foreground outline-none"
      >
        {!cities.length && <option value="">{citiesError ? 'Market list unavailable' : 'No configured markets'}</option>}
        {cities.map((city) => {
          const value = typeof city === 'string' ? city : city.city_name || city.city;
          return (
            <option key={value} value={value} className="bg-background normal-case text-foreground">
              {value}
            </option>
          );
        })}
      </select>
      <ChevronDown size={12} className="pointer-events-none absolute right-2 text-muted-foreground" aria-hidden />
    </label>
  );
}
