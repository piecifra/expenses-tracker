-- Schema version 8: a Hotel category (hotels, Airbnb…). Not flagged as Travel: tagged with a trip it shows under
-- Travel in the charts and as Hotel in the trip's split. Only for existing databases (new ones get it from the seed).
INSERT INTO categories(name, color, essential, is_travel, is_rent, sort)
SELECT 'Hotel', '#fd79a8', 0, 0, 0, COALESCE((SELECT sort FROM categories WHERE name = 'Travel'), 0)
WHERE EXISTS (SELECT 1 FROM categories) AND NOT EXISTS (SELECT 1 FROM categories WHERE name = 'Hotel');
