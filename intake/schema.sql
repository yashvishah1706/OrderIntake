create table if not exists orders(
  id serial primary key, doc_hash text unique not null, customer text, po text, source text not null,
  status text not null check (status in ('review','ready','posted','rejected','failed')),
  reasons text[] not null default '{}', erp_id text, attempts int not null default 0,
  suggestions jsonb not null default '[]');
create unique index if not exists one_live_po on orders(customer, po) where status in ('ready','posted');
create table if not exists lines(
  order_id int not null references orders(id) on delete cascade, n int not null,
  raw text not null, item text, part text, qty int, price numeric, how text, primary key(order_id, n));
create table if not exists aliases(customer text, alias text, part text not null, primary key(customer, alias));
create table if not exists audit(id serial primary key, at timestamptz default now(), actor text, action text, order_id int, detail jsonb);
create table if not exists documents(customer text not null, doc_id text primary key, title text not null, body text not null);
create table if not exists agreed_prices(customer text not null, part text not null, doc_id text not null references documents(doc_id),
  price numeric not null check (price > 0), primary key(customer, part));
create table if not exists feedback(id serial primary key, at timestamptz default now(), customer text not null, question text not null,
  answer text not null, verdict text not null check (verdict in ('right','wrong')), part_said text, correct_part text, note text);
