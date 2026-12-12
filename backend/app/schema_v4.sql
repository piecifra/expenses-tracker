-- Schema version 4: "In Italy" becomes the more general "Hometown trip" (time spent back home with family,
-- holiday or teleworking from there).
ALTER TABLE expenses RENAME COLUMN in_italy TO home_trip;
