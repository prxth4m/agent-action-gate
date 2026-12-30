-- False if a part of the result was not kept: it was too long, or could not be read as text.
ALTER TABLE calls ADD COLUMN result_whole boolean NOT NULL DEFAULT true;
