import threading

from peewee import *
from peewee import Alias
from peewee import CompoundSelectQuery
from peewee import FieldAlias
from peewee import Metadata
from peewee import Node


_clone_set = lambda s: set(s) if s else set()


def model_to_dict(model, recurse=True, backrefs=False, only=None,
                  exclude=None, seen=None, extra_attrs=None,
                  fields_from_query=None, max_depth=None, manytomany=False):
    """
    Convert a model instance (and any related objects) to a dictionary.

    :param bool recurse: Whether foreign-keys should be recursed.
    :param bool backrefs: Whether lists of related objects should be recursed.
    :param only: A list (or set) of field instances indicating which fields
        should be included.
    :param exclude: A list (or set) of field instances that should be
        excluded from the dictionary.
    :param list extra_attrs: Names of model instance attributes or methods
        that should be included.
    :param SelectQuery fields_from_query: Query that was source of model. Take
        fields explicitly selected by the query and serialize them.
    :param int max_depth: Maximum depth to recurse, None or < 0 means no max.
    :param bool manytomany: Process many-to-many fields.
    """
    max_depth = -1 if max_depth is None else max_depth
    if max_depth == 0:
        recurse = False

    only = _clone_set(only)
    extra_attrs = _clone_set(extra_attrs)
    should_skip = lambda n: (n in exclude) or (only and (n not in only))

    if fields_from_query is not None:
        only.add('__sentinel__')  # Add a placeholder to make non-empty.
        for item in fields_from_query._returning:
            if isinstance(item, FieldAlias) and \
               item.source is fields_from_query.model:
                only.add(item.field)
            elif isinstance(item, Field):
                only.add(item)
            elif isinstance(item, Alias):
                extra_attrs.add(item._alias)

    data = {}
    exclude = _clone_set(exclude)
    seen = _clone_set(seen)
    exclude |= seen
    model_class = type(model)

    def to_dict(obj, **kwargs):
        return model_to_dict(obj, recurse=recurse, backrefs=backrefs,
                             only=only, exclude=exclude,
                             max_depth=max_depth - 1, **kwargs)

    if manytomany:
        for name, m2m in model._meta.manytomany.items():
            if should_skip(m2m):
                continue

            exclude.update((m2m, m2m.rel_model._meta.manytomany[m2m.backref]))
            exclude.update(m2m.through_model._meta.refs)
            data[name] = [to_dict(obj) for obj in getattr(model, name)]

    for field in model._meta.sorted_fields:
        if should_skip(field):
            continue

        field_data = model.__data__.get(field.name)
        if isinstance(field, ForeignKeyField) and recurse and field.lazy_load:
            # rel_obj may be None despite a fk value: a cached outer-join miss.
            rel_obj = getattr(model, field.name) \
                if field_data is not None else None
            if rel_obj is not None:
                field_data = to_dict(rel_obj, seen=seen | set((field,)))
            else:
                field_data = None

        data[field.name] = field_data

    for attr_name in extra_attrs:
        attr = getattr(model, attr_name)
        data[attr_name] = attr() if callable(attr) else attr

    if backrefs and recurse:
        for foreign_key in model._meta.backrefs:
            if foreign_key.backref == '+': continue
            descriptor = getattr(model_class, foreign_key.backref)
            if descriptor in exclude or foreign_key in exclude:
                continue
            if only and (descriptor not in only) and (foreign_key not in only):
                continue

            exclude.add(foreign_key)
            data[foreign_key.backref] = [
                to_dict(obj) for obj in getattr(model, foreign_key.backref)]

    return data


def update_model_from_dict(instance, data, ignore_unknown=False):
    meta = instance._meta
    backrefs = dict([(fk.backref, fk) for fk in meta.backrefs])

    for key, value in data.items():
        if key in meta.combined:
            field = meta.combined[key]
            is_backref = False
        elif key in backrefs:
            field = backrefs[key]
            is_backref = True
        elif ignore_unknown and key not in meta.manytomany:
            # Assigning to a many-to-many would write to the database.
            setattr(instance, key, value)
            continue
        else:
            raise AttributeError('Unrecognized attribute "%s" for model '
                                 'class %s.' % (key, type(instance)))

        is_foreign_key = isinstance(field, ForeignKeyField)

        if not is_backref and is_foreign_key and isinstance(value, dict):
            rel_instance = instance.__rel__.get(field.name)
            if rel_instance is None:
                rel_id = instance.__data__.get(field.name)
                if rel_id is None:
                    rel_instance = field.rel_model()
                else:
                    # The related row exists but is not loaded, keep its id.
                    rel_instance = field.rel_model(__no_default__=True)
                    setattr(rel_instance, field.rel_field.name, rel_id)
            setattr(
                instance,
                field.name,
                update_model_from_dict(rel_instance, value, ignore_unknown))
        elif is_backref:
            instances = [
                dict_to_model(field.model, row_data, ignore_unknown)
                for row_data in value or ()]
            for rel_instance in instances:
                setattr(rel_instance, field.name, instance)
            setattr(instance, field.backref, instances)
        else:
            setattr(instance, field.name, value)

    return instance


def dict_to_model(model_class, data, ignore_unknown=False):
    return update_model_from_dict(model_class(), data, ignore_unknown)


def insert_where(cls, data, where=None):
    """
    Helper for generating conditional INSERT queries.

    For example, prevent INSERTing a new tweet if the user has tweeted within
    the last hour::

        INSERT INTO "tweet" ("user_id", "content", "timestamp")
        SELECT 234, 'some content', now()
        WHERE NOT EXISTS (
            SELECT 1 FROM "tweet"
            WHERE user_id = 234 AND timestamp > now() - interval '1 hour')

    Using this helper:

        cond = ~fn.EXISTS(Tweet.select().where(
            Tweet.user == user_obj,
            Tweet.timestamp > one_hour_ago))

        iq = insert_where(Tweet, {
            Tweet.user: user_obj,
            Tweet.content: 'some content'}, where=cond)

        res = iq.execute()
    """
    data = {getattr(cls, key) if isinstance(key, str) else key: value
            for key, value in data.items()}
    for field, default in cls._meta.defaults.items():
        if field not in data:
            data[field] = default() if callable(default) else default

    # Convert values as a regular INSERT would.
    values = []
    for field, value in data.items():
        is_fk = isinstance(field, ForeignKeyField)
        if not isinstance(value, Node) or (is_fk and isinstance(value, Model)):
            value = AsIs(value, getattr(field, 'db_value', None))
        values.append(value)
    sq = Select(columns=values).where(where)
    return cls.insert_from(sq, list(data)).as_rowcount()


class ReconnectMixin(object):
    """
    Mixin class that attempts to automatically reconnect to the database under
    certain error conditions.

    For example, MySQL servers will typically close connections that are idle
    for 28800 seconds ("wait_timeout" setting). If your application makes use
    of long-lived connections, you may find your connections are closed after
    a period of no activity. This mixin will attempt to reconnect automatically
    when these errors occur.

    This mixin class probably should not be used with Postgres (unless you
    REALLY know what you are doing) and definitely has no business being used
    with Sqlite. If you wish to use with Postgres, you will need to adapt the
    `reconnect_errors` attribute to something appropriate for Postgres.
    """
    reconnect_errors = (
        # Error class, error message fragment (or empty string for all).
        (OperationalError, '2006'),  # MySQL server has gone away.
        (OperationalError, '2013'),  # Lost connection to MySQL server.
        (OperationalError, '2014'),  # Commands out of sync.
        (OperationalError, '4031'),  # Client interaction timeout.
        (InterfaceError, "(0, '')"),  # Dead connection reused (pymysql).

        # mysql-connector raises a slightly different error when an idle
        # connection is terminated by the server. This is equivalent to 2013.
        (OperationalError, 'MySQL Connection not available.'),

        # Postgres error examples:
        #(OperationalError, 'server closed the connection'),  # psycopg2.
        #(InterfaceError, 'connection already closed'),  # psycopg2.
        #(OperationalError, 'terminating connection'),  # psycopg3.
        #(OperationalError, 'the connection is closed'),  # psycopg3.
    )

    def __init__(self, *args, **kwargs):
        super(ReconnectMixin, self).__init__(*args, **kwargs)

        # Normalize the reconnect errors to a more efficient data-structure.
        self._reconnect_errors = {}
        for exc_class, err_fragment in self.reconnect_errors:
            self._reconnect_errors.setdefault(exc_class, []).append(
                err_fragment.lower())

    def execute_sql(self, sql, params=None):
        return self._reconnect(super(ReconnectMixin, self).execute_sql,
                               sql, params)

    def begin(self, *args, **kwargs):
        return self._reconnect(super(ReconnectMixin, self).begin,
                               *args, **kwargs)

    def _reconnect(self, func, *args, **kwargs):
        try:
            return func(*args, **kwargs)
        except Exception as exc:
            # If we are in a transaction, do not reconnect silently as
            # any changes could be lost.
            if self.in_transaction():
                raise exc

            exc_class = type(exc)
            if exc_class not in self._reconnect_errors:
                raise exc

            exc_repr = str(exc).lower()
            for err_fragment in self._reconnect_errors[exc_class]:
                if err_fragment in exc_repr:
                    break
            else:
                raise exc

            if not self.is_closed():
                self.close()
                self.connect()

            return func(*args, **kwargs)


def resolve_multimodel_query(query, key='_model_identifier'):
    mapping = {}
    # Add the identifier to a private copy of each SELECT in the compound.
    query = query.clone()
    accum = [query]
    while accum:
        curr = accum.pop()
        if isinstance(curr, CompoundSelectQuery):
            curr.lhs = curr.lhs.clone()
            curr.rhs = curr.rhs.clone()
            accum.extend((curr.lhs, curr.rhs))
            continue

        model_class = curr.model
        name = model_class._meta.table_name
        mapping[name] = model_class
        curr._returning = tuple(curr._returning) + (Value(name).alias(key),)

    def wrapped_iterator():
        for row in query.dicts().iterator():
            identifier = row.pop(key)
            model = mapping[identifier]
            yield model(__no_default__=True, **row)

    return wrapped_iterator()


class ThreadSafeDatabaseMetadata(Metadata):
    """
    Metadata class to allow swapping database at run-time in a multi-threaded
    application. To use:

    class Base(Model):
        class Meta:
            model_metadata_class = ThreadSafeDatabaseMetadata
    """
    def __init__(self, *args, **kwargs):
        # The database and table attributes are stored in a thread-local.
        self._database = None
        self._lock = threading.Lock()
        self._local = threading.local()
        super(ThreadSafeDatabaseMetadata, self).__init__(*args, **kwargs)

    def _get_db(self):
        return getattr(self._local, 'database', self._database)
    def _set_db(self, db):
        if self._database is None:
            self._database = db
        self._local.database = db
    database = property(_get_db, _set_db)

    def set_database(self, database):
        with self._lock:
            return super(ThreadSafeDatabaseMetadata,
                         self).set_database(database)

    def _get_table(self):
        return getattr(self._local, 'table', None)
    def _set_table(self, table):
        self._local.table = table
    _table = property(_get_table, _set_table)
