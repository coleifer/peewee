import csv
import datetime
import json
import operator
import os
import tempfile
from io import StringIO

from peewee import *
from playhouse.dataset import DataSet

from .base import ModelTestCase
from .base import TestModel
from .base import get_sqlite_db
from .base import requires_models
from .base import requires_postgresql
from .base import skip_if


db = get_sqlite_db()


class User(TestModel):
    username = TextField(primary_key=True)

class Note(TestModel):
    user = ForeignKeyField(User)
    content = TextField()
    timestamp = DateTimeField()
    status = IntegerField(default=1)
    data = BlobField()

class Category(TestModel):
    name = TextField()
    parent = ForeignKeyField('self', null=True)

class Bin(TestModel):
    data = BlobField()
    ts = DateTimeField()


class TestDataSet(ModelTestCase):
    database = db
    requires = [User, Note, Category]
    names = ['charlie', 'huey', 'peewee', 'mickey', 'zaizee']

    def setUp(self):
        if os.path.exists(self.database.database):
            os.unlink(self.database.database)
        super(TestDataSet, self).setUp()

        self.dataset = DataSet('sqlite:///%s' % self.database.database)

    def tearDown(self):
        self.dataset.close()
        super(TestDataSet, self).tearDown()

    def test_create_index(self):
        users = self.dataset['users']
        users.insert(username='u0')

        users.create_index(['username'], True)
        with self.assertRaises(IntegrityError):
            users.insert(username='u0')

    def test_context_manager(self):
        with DataSet('sqlite:///:memory:') as ds:
            ds['t'].insert(a=1)
            self.assertEqual(list(ds['t']), [{'id': 1, 'a': 1}])

    def test_column_order_and_types(self):
        table = self.dataset['ct']
        table.insert(z=1, y=1.5, x=b'\xff\x00', w='w')
        self.assertEqual(table.columns, ['id', 'z', 'y', 'x', 'w'])
        self.assertEqual(table.find_one()['x'], b'\xff\x00')

        fields = table.model_class._meta.fields
        for value, field_class in ((1, BigIntegerField), (1.5, DoubleField),
                                   (b'\xff', BlobField)):
            self.assertIs(table._guess_field_type(value), field_class)

    def test_nested_values(self):
        table = self.dataset['nv']
        table.insert(k=1, tags=['a', None])
        self.assertEqual(table.find_one()['tags'], '["a", null]')
        self.assertEqual(table.find(tags=['a', None]).count(), 1)

        table.update(columns=['k'], k=1, tags={'b': True})
        self.assertEqual(table.find_one()['tags'], '{"b": true}')
        self.assertEqual(table.find(tags={'b': True}).count(), 1)

        table.thaw(format='json', file_obj=StringIO('[{"tags": ["c"]}]'))
        self.assertEqual(table.find(tags=['c']).count(), 1)

    def test_column_names(self):
        table = self.dataset['cn']
        table.insert(**{'First Name': 'huey', 'order': 1})
        table.create_index(['order'])
        table.create_index(['First Name'], unique=True)
        table.create_index(['id DESC'])  # SQL is allowed.
        self.assertEqual(table.find_one(**{'First Name': 'huey'})['order'], 1)
        table.update(columns=['First Name'], order=2, **{'First Name': 'huey'})
        self.assertEqual(table.find_one()['order'], 2)

    def test_setitem_constraint(self):
        table = self.dataset['sc']
        table.insert(name='huey')
        table.create_index(['name'], unique=True)
        data = {'name': 'zaizee'}
        table[1] = data
        self.assertEqual(data, {'name': 'zaizee'})
        with self.assertRaises(IntegrityError):
            table[2] = data
        self.assertEqual(list(table), [{'id': 1, 'name': 'zaizee'}])

    def test_freeze_thaw_newlines(self):
        value = 'a\r\nb\rc\nd'
        self.dataset['n1'].insert(value=value)
        with tempfile.TemporaryDirectory() as path:
            filename = os.path.join(path, 'n1.csv')
            self.dataset['n1'].freeze(format='csv', filename=filename)
            self.dataset['n2'].thaw(format='csv', filename=filename)
        self.assertEqual(self.dataset['n2'].find_one()['value'], value)

    def test_pass_database(self):
        db = SqliteDatabase(':memory:')
        dataset = DataSet(db)
        self.assertEqual(dataset._database_path, ':memory:')

        users = dataset['users']
        users.insert(username='charlie')
        self.assertEqual(list(users), [{'id': 1, 'username': 'charlie'}])

    def test_with_views(self):
        self.dataset.query('CREATE VIEW notes_public AS '
                           'SELECT content, timestamp FROM note '
                           'WHERE status = 1 ORDER BY timestamp DESC')
        try:
            self.assertTrue('notes_public' in self.dataset.views)
            self.assertFalse('notes_public' in self.dataset.tables)

            users = self.dataset['user']
            with self.dataset.transaction():
                users.insert(username='charlie')
                users.insert(username='huey')

            notes = self.dataset['note']
            for i, (ct, st) in enumerate([('n1', 1), ('n2', 2), ('n3', 1)]):
                notes.insert(content=ct, status=st, user_id='charlie',
                             timestamp=datetime.datetime(2022, 1, 1 + i),
                             data=b'')

            self.assertFalse('notes_public' in self.dataset)

            # Create a new dataset instance with views enabled.
            dataset = DataSet(self.dataset._database, include_views=True)
            self.assertTrue('notes_public' in dataset)
            public = dataset['notes_public']
            self.assertEqual(public.columns, ['content', 'timestamp'])
            self.assertEqual(list(public), [
                {'content': 'n3', 'timestamp': datetime.datetime(2022, 1, 3)},
                {'content': 'n1', 'timestamp': datetime.datetime(2022, 1, 1)}])
        finally:
            self.dataset.query('DROP VIEW notes_public')

    def test_item_apis(self):
        dataset = DataSet('sqlite:///:memory:')
        users = dataset['users']
        users.insert(username='charlie')
        self.assertEqual(list(users), [{'id': 1, 'username': 'charlie'}])

        users[2] = {'username': 'huey', 'color': 'white'}
        self.assertEqual(list(users), [
            {'id': 1, 'username': 'charlie', 'color': None},
            {'id': 2, 'username': 'huey', 'color': 'white'}])

        users[2] = {'username': 'huey-x', 'kind': 'cat'}
        self.assertEqual(list(users), [
            {'id': 1, 'username': 'charlie', 'color': None, 'kind': None},
            {'id': 2, 'username': 'huey-x', 'color': 'white', 'kind': 'cat'}])

        del users[2]
        self.assertEqual(list(users), [
            {'id': 1, 'username': 'charlie', 'color': None, 'kind': None}])

        users[1] = {'kind': 'person'}
        users[2] = {'username': 'zaizee'}
        users[2] = {'kind': 'cat'}
        self.assertEqual(list(users), [
            {'id': 1, 'username': 'charlie', 'color': None, 'kind': 'person'},
            {'id': 2, 'username': 'zaizee', 'color': None, 'kind': 'cat'}])

    def test_model_kwargs_preserved(self):
        dataset = DataSet('sqlite:///:memory:', bare_fields=True)
        users = dataset['users']
        users.insert(username='charlie')

        def assertBare():
            fields = users.model_class._meta.sorted_fields
            self.assertTrue(all(type(f) is BareField for f in fields))

        # Adding a column alters the table and refreshes the model cache.
        users.insert(username='huey', color='white')
        assertBare()
        dataset.update_cache()
        assertBare()

    def create_users(self, n=2):
        user = self.dataset['user']
        for i in range(min(n, len(self.names))):
            user.insert(username=self.names[i])

    def test_special_char_table(self):
        self.database.execute_sql('CREATE TABLE "hello!!world" ("data" TEXT);')
        self.database.execute_sql('INSERT INTO "hello!!world" VALUES (?)',
                                  ('test',))
        ds = DataSet('sqlite:///%s' % self.database.database)
        table = ds['hello!!world']
        model = table.model_class
        self.assertEqual(model._meta.table_name, 'hello!!world')

    def test_column_preservation(self):
        ds = DataSet('sqlite:///:memory:')
        books = ds['books']
        books.insert(book_id='BOOK1')
        books.insert(bookId='BOOK2')
        data = [(row['book_id'] or '', row['bookId'] or '') for row in books]
        self.assertEqual(sorted(data), [
            ('', 'BOOK2'),
            ('BOOK1', '')])

    def test_case_insensitive(self):
        db.execute_sql('CREATE TABLE "SomeTable" (data TEXT);')
        tables = sorted(self.dataset.tables)
        self.assertEqual(tables, ['SomeTable', 'category', 'note', 'user'])

        table = self.dataset['HueyMickey']
        self.assertEqual(table.model_class._meta.table_name, 'HueyMickey')
        tables = sorted(self.dataset.tables)
        self.assertEqual(
            tables,
            ['HueyMickey', 'SomeTable', 'category', 'note', 'user'])

        # Subsequent lookup succeeds.
        self.dataset['HueyMickey']

    def test_introspect(self):
        tables = sorted(self.dataset.tables)
        self.assertEqual(tables, ['category', 'note', 'user'])

        user = self.dataset['user']
        columns = sorted(user.columns)
        self.assertEqual(columns, ['username'])

        note = self.dataset['note']
        columns = sorted(note.columns)
        self.assertEqual(columns, ['content', 'data', 'id', 'status',
                                   'timestamp', 'user_id'])

        category = self.dataset['category']
        columns = sorted(category.columns)
        self.assertEqual(columns, ['id', 'name', 'parent_id'])

    def test_update_cache(self):
        self.assertEqual(sorted(self.dataset.tables),
                         ['category', 'note', 'user'])

        db.execute_sql('create table "foo" (id INTEGER, data TEXT)')
        Foo = self.dataset['foo']
        self.assertEqual(sorted(Foo.columns), ['data', 'id'])
        self.assertTrue('foo' in self.dataset._models)

        self.dataset._models['foo'].drop_table()
        self.dataset.update_cache()
        self.assertTrue('foo' not in self.database.get_tables())

        # This will create the table again.
        Foo = self.dataset['foo']
        self.assertTrue('foo' in self.database.get_tables())
        self.assertEqual(Foo.columns, ['id'])

    def assertQuery(self, query, expected, sort_key='id'):
        key = operator.itemgetter(sort_key)
        self.assertEqual(
            sorted(list(query), key=key),
            sorted(expected, key=key))

    def test_insert(self):
        self.create_users()
        user = self.dataset['user']

        expected = [
            {'username': 'charlie'},
            {'username': 'huey'}]
        self.assertQuery(user.all(), expected, 'username')

        user.insert(username='mickey', age=5)
        expected = [
            {'username': 'charlie', 'age': None},
            {'username': 'huey', 'age': None},
            {'username': 'mickey', 'age': 5}]
        self.assertQuery(user.all(), expected, 'username')

        query = user.find(username='charlie')
        expected = [{'username': 'charlie', 'age': None}]
        self.assertQuery(query, expected, 'username')

        self.assertEqual(
            user.find_one(username='mickey'),
            {'username': 'mickey', 'age': 5})

        self.assertTrue(user.find_one(username='xx') is None)

    def test_update(self):
        self.create_users()
        user = self.dataset['user']

        self.assertEqual(user.update(favorite_color='green'), 2)
        expected = [
            {'username': 'charlie', 'favorite_color': 'green'},
            {'username': 'huey', 'favorite_color': 'green'}]
        self.assertQuery(user.all(), expected, 'username')

        res = user.update(
            favorite_color='blue',
            username='huey',
            columns=['username'])
        self.assertEqual(res, 1)
        expected[1]['favorite_color'] = 'blue'
        self.assertQuery(user.all(), expected, 'username')

    def test_delete(self):
        self.create_users()
        user = self.dataset['user']
        self.assertEqual(user.delete(username='huey'), 1)
        self.assertEqual(list(user.all()), [{'username': 'charlie'}])

    def test_find(self):
        self.create_users(5)
        user = self.dataset['user']

        def assertUsernames(query, expected):
            self.assertEqual(
                sorted(row['username'] for row in query),
                sorted(expected))

        assertUsernames(user.all(), self.names)
        assertUsernames(user.find(), self.names)
        assertUsernames(user.find(username='charlie'), ['charlie'])
        assertUsernames(user.find(username='missing'), [])

        user.update(favorite_color='green')
        for username in ['zaizee', 'huey']:
            user.update(
                favorite_color='blue',
                username=username,
                columns=['username'])

        assertUsernames(
            user.find(favorite_color='green'),
            ['charlie', 'mickey', 'peewee'])
        assertUsernames(
            user.find(favorite_color='blue'),
            ['zaizee', 'huey'])
        assertUsernames(
            user.find(favorite_color='green', username='peewee'),
            ['peewee'])

        self.assertEqual(
            user.find_one(username='charlie'),
            {'username': 'charlie', 'favorite_color': 'green'})

    def test_magic_methods(self):
        self.create_users(5)
        user = self.dataset['user']

        # __len__()
        self.assertEqual(len(user), 5)

        # __iter__()
        users = sorted([u for u in user], key=operator.itemgetter('username'))
        self.assertEqual(users[0], {'username': 'charlie'})
        self.assertEqual(users[-1], {'username': 'zaizee'})

        # __contains__()
        self.assertTrue('user' in self.dataset)
        self.assertFalse('missing' in self.dataset)

    def test_foreign_keys(self):
        user = self.dataset['user']
        user.insert(username='charlie')

        note = self.dataset['note']
        for i in range(1, 4):
            note.insert(
                content='note %s' % i,
                timestamp=datetime.date(2014, 1, i),
                status=i,
                user_id='charlie',
                data=b'')

        notes = sorted(note.all(), key=operator.itemgetter('id'))
        self.assertEqual(notes[0], {
            'content': 'note 1',
            'data': b'',
            'id': 1,
            'status': 1,
            'timestamp': datetime.datetime(2014, 1, 1),
            'user_id': 'charlie'})
        self.assertEqual(notes[-1], {
            'content': 'note 3',
            'data': b'',
            'id': 3,
            'status': 3,
            'timestamp': datetime.datetime(2014, 1, 3),
            'user_id': 'charlie'})

        user.insert(username='mickey')
        note.update(user_id='mickey', id=3, columns=['id'])

        self.assertEqual(note.find(user_id='charlie').count(), 2)
        self.assertEqual(note.find(user_id='mickey').count(), 1)

        category = self.dataset['category']
        category.insert(name='c1')
        c1 = category.find_one(name='c1')
        self.assertEqual(c1, {'id': 1, 'name': 'c1', 'parent_id': None})

        category.insert(name='c2', parent_id=1)
        c2 = category.find_one(parent_id=1)
        self.assertEqual(c2, {'id': 2, 'name': 'c2', 'parent_id': 1})

        self.assertEqual(category.delete(parent_id=1), 1)
        self.assertEqual(list(category.all()), [c1])

    def test_transactions(self):
        user = self.dataset['user']
        with self.dataset.transaction() as txn:
            user.insert(username='u1')
            with self.dataset.transaction() as txn2:
                user.insert(username='u2')
                txn2.rollback()

            with self.dataset.transaction() as txn3:
                user.insert(username='u3')
                with self.dataset.transaction() as txn4:
                    user.insert(username='u4')
                txn3.rollback()

            with self.dataset.transaction() as txn5:
                user.insert(username='u5')
                with self.dataset.transaction() as txn6:
                    with self.dataset.transaction() as txn7:
                        user.insert(username='u6')
                        txn7.rollback()
                    user.insert(username='u7')

            user.insert(username='u8')

        self.assertQuery(user.all(), [
            {'username': 'u1'},
            {'username': 'u5'},
            {'username': 'u7'},
            {'username': 'u8'},
        ], 'username')

    def test_export(self):
        self.create_users()
        user = self.dataset['user']

        buf = StringIO()
        self.dataset.freeze(user.all(), 'json', file_obj=buf)
        self.assertEqual(buf.getvalue(), (
            '[{"username": "charlie"}, {"username": "huey"}]'))

        buf = StringIO()
        self.dataset.freeze(user.all(), 'csv', file_obj=buf)
        self.assertEqual(buf.getvalue().splitlines(), [
            'username',
            'charlie',
            'huey'])

    def test_freeze_thaw_nulls(self):
        self.dataset._database.execute_sql(
            'create table nt (id integer primary key, ts datetime, '
            'data blob, num integer, label text)')
        try:
            self.dataset.update_cache('nt')
            nt = self.dataset['nt']
            variants = (('json', {}),
                        ('json', {'iso8601_datetimes': True}),
                        ('json', {'base64_bytes': True}),
                        ('csv', {}),
                        ('csv', {'iso8601_datetimes': True}))
            for fmt, kwargs in variants:
                nt.insert(label='x')
                buf = StringIO()
                self.dataset.freeze(nt.all(), fmt, file_obj=buf, **kwargs)
                nt.delete()
                buf.seek(0)
                n = nt.thaw(format=fmt, file_obj=buf, **kwargs)
                self.assertEqual(n, 1)
                row = list(nt.all())[0]
                self.assertEqual(
                    (row['ts'], row['data'], row['num'], row['label']),
                    (None, None, None, 'x'), (fmt, kwargs))
                nt.delete()
        finally:
            self.dataset._database.execute_sql('drop table nt')

    def test_freeze_thaw_csv_utf8(self):
        self._test_freeze_thaw_utf8('csv')

    def test_freeze_thaw_json_utf8(self):
        self._test_freeze_thaw_utf8('json')

    def _test_freeze_thaw_utf8(self, fmt):
        username_bytes = b'\xd0\x92obby'  # Bobby with cyrillic "B".
        username_str = username_bytes.decode('utf8')
        u = User.create(username=username_str)

        # Freeze the data as a the given format.
        user = self.dataset['user']
        filename = tempfile.mktemp()  # Get a filename.
        self.dataset.freeze(user.all(), fmt, filename)

        # Clear out the table and reload.
        User.delete().execute()
        self.assertEqual(list(user.all()), [])

        # Thaw the frozen data.
        n = user.thaw(format=fmt, filename=filename)
        self.assertEqual(n, 1)
        self.assertEqual(list(user.all()), [{'username': username_str}])

    def test_freeze_thaw(self):
        user = self.dataset['user']
        user.insert(username='charlie')

        note = self.dataset['note']
        note_ts = datetime.datetime(2017, 1, 2, 3, 4, 5)
        note.insert(content='foo', timestamp=note_ts, user_id='charlie',
                    status=2, data=b'\xff\x00\xcc')

        buf = StringIO()
        self.dataset.freeze(note.all(), 'json', file_obj=buf)
        self.assertEqual(json.loads(buf.getvalue()), [{
            'id': 1,
            'user_id': 'charlie',
            'content': 'foo',
            'status': 2,
            'timestamp': '2017-01-02 03:04:05',
            'data': 'ff00cc'}])

        note.delete(id=1)
        self.assertEqual(list(note.all()), [])

        buf.seek(0)
        note.thaw(format='json', file_obj=buf)
        self.assertEqual(list(note.all()), [{
            'id': 1,
            'user_id': 'charlie',
            'content': 'foo',
            'status': 2,
            'timestamp': note_ts,
            'data': b'\xff\x00\xcc'}])

    @requires_models(Bin)
    def test_freeze_thaw_datatypes_json(self):
        Bin = self.dataset['bin']
        ts = datetime.datetime(2026, 1, 2, 3, 4, 5,
                               tzinfo=datetime.timezone.utc)

        Bin.insert(data=b'\xff\x00\xcc', ts=ts)

        buf = StringIO()
        self.dataset.freeze(Bin.all(), 'json', file_obj=buf)
        self.assertEqual(json.loads(buf.getvalue()), [{
            'id': 1,
            'data': 'ff00cc',
            'ts': '2026-01-02 03:04:05+00:00'}])

        Bin.delete(id=1)
        buf.seek(0)
        Bin.thaw(format='json', file_obj=buf)

        self.assertEqual(list(Bin.all()), [{
            'id': 1,
            'data': b'\xff\x00\xcc',
            'ts': ts}])

        buf = StringIO()
        self.dataset.freeze(Bin.all(), 'json', file_obj=buf,
                            iso8601_datetimes=True, base64_bytes=True)
        self.assertEqual(json.loads(buf.getvalue()), [{
            'id': 1,
            'data': '_wDM',
            'ts': '2026-01-02T03:04:05+00:00'}])

        Bin.delete(id=1)
        buf.seek(0)
        Bin.thaw(format='json', file_obj=buf, iso8601_datetimes=True,
                 base64_bytes=True)

        self.assertEqual(list(Bin.all()), [{
            'id': 1,
            'data': b'\xff\x00\xcc',
            'ts': ts}])

    @requires_models(Bin)
    def test_freeze_thaw_datatypes_csv(self):
        Bin = self.dataset['bin']
        ts = datetime.datetime(2026, 1, 2, 3, 4, 5,
                               tzinfo=datetime.timezone.utc)

        Bin.insert(data=b'\xff\x00\xcc', ts=ts)

        buf = StringIO()
        self.dataset.freeze(Bin.all(), 'csv', file_obj=buf)
        self.assertEqual(buf.getvalue().splitlines(), [
            'id,data,ts',
            '1,ff00cc,2026-01-02 03:04:05+00:00'])

        Bin.delete(id=1)
        buf.seek(0)
        Bin.thaw(format='csv', file_obj=buf)

        self.assertEqual(list(Bin.all()), [{
            'id': 1,
            'data': b'\xff\x00\xcc',
            'ts': ts}])

        buf = StringIO()
        self.dataset.freeze(Bin.all(), 'csv', file_obj=buf,
                            iso8601_datetimes=True, base64_bytes=True)
        self.assertEqual(buf.getvalue().splitlines(), [
            'id,data,ts',
            '1,_wDM,2026-01-02T03:04:05+00:00'])

        Bin.delete(id=1)
        buf.seek(0)
        Bin.thaw(format='csv', file_obj=buf, iso8601_datetimes=True,
                 base64_bytes=True)

        self.assertEqual(list(Bin.all()), [{
            'id': 1,
            'data': b'\xff\x00\xcc',
            'ts': ts}])

    def test_table_column_creation(self):
        table = self.dataset['people']
        table.insert(name='charlie')
        self.assertEqual(table.columns, ['id', 'name'])
        self.assertEqual(list(table.all()), [{'id': 1, 'name': 'charlie'}])

    def test_table_column_creation_field_col(self):
        table = self.dataset['people']
        table.insert(**{'First Name': 'charlie'})
        self.assertEqual(table.columns, ['id', 'First_Name'])
        self.assertEqual(list(table.all()), [{'id': 1, 'First_Name': 'charlie'}])

        table.insert(**{'First Name': 'huey'})
        self.assertEqual(table.columns, ['id', 'First_Name'])
        self.assertEqual(list(table.all().order_by(table.model_class.id)), [
            {'id': 1, 'First_Name': 'charlie'},
            {'id': 2, 'First_Name': 'huey'}])

    def test_import_json(self):
        table = self.dataset['people']
        table.insert(name='charlie')

        data = [
            {'name': 'zaizee', 'foo': 1},
            {'name': 'huey'},
            {'name': 'mickey', 'foo': 2},
            {'bar': None}]
        buf = StringIO()
        json.dump(data, buf)
        buf.seek(0)

        # All rows but the last will be inserted.
        count = self.dataset.thaw('people', 'json', file_obj=buf, strict=True)
        self.assertEqual(count, 3)

        names = [row['name'] for row in self.dataset['people'].all()]
        self.assertEqual(
            set(names),
            set(['charlie', 'huey', 'mickey', 'zaizee']))

        # The columns have not changed.
        self.assertEqual(table.columns, ['id', 'name'])

        # No rows are inserted because no column overlap between `user` and the
        # provided data.
        buf.seek(0)
        count = self.dataset.thaw('user', 'json', file_obj=buf, strict=True)
        self.assertEqual(count, 0)

        # Create a new table and load all data into it.
        table = self.dataset['more_people']

        # All rows and columns will be inserted.
        buf.seek(0)
        count = self.dataset.thaw('more_people', 'json', file_obj=buf)
        self.assertEqual(count, 4)

        self.assertEqual(
            set(table.columns),
            set(['id', 'name', 'bar', 'foo']))
        self.assertEqual(sorted(table.all(), key=lambda row: row['id']), [
            {'id': 1, 'name': 'zaizee', 'foo': 1, 'bar': None},
            {'id': 2, 'name': 'huey', 'foo': None, 'bar': None},
            {'id': 3, 'name': 'mickey', 'foo': 2, 'bar': None},
            {'id': 4, 'name': None, 'foo': None, 'bar': None},
        ])

    def test_import_csv_no_header(self):
        table = self.dataset['people']
        table.insert(name='charlie')
        buf = StringIO()
        writer = csv.writer(buf)
        writer.writerow(['10', 'nuggie'])
        buf.seek(0)
        count = self.dataset.thaw('people', 'csv', file_obj=buf, header=False)
        self.assertEqual(count, 1)
        row, = [r for r in self.dataset['people'].all() if r['id'] == 10]
        self.assertEqual(row['name'], 'nuggie')

    def test_import_csv_blank_lines(self):
        buf = StringIO('\nname,age\nhuey,1\n\nmickey,2\n\n')
        count = self.dataset.thaw('people', 'csv', file_obj=buf)
        self.assertEqual(count, 2)

    def test_self_referential_fk(self):
        self.dataset._database.execute_sql(
            'CREATE TABLE selfref ('
            'id INTEGER PRIMARY KEY, '
            'parent_id INTEGER REFERENCES selfref (id))')
        table = self.dataset['selfref']
        self.assertTrue('parent_id' in table.columns)

    def test_import_csv(self):
        table = self.dataset['people']
        table.insert(name='charlie')

        data = [
            ('zaizee', 1, None),
            ('huey', 2, 'foo'),
            ('mickey', 3, 'baze')]
        buf = StringIO()
        writer = csv.writer(buf)
        writer.writerow(['name', 'foo', 'bar'])
        writer.writerows(data)

        buf.seek(0)
        count = self.dataset.thaw('people', 'csv', file_obj=buf, strict=True)
        self.assertEqual(count, 3)

        names = [row['name'] for row in self.dataset['people'].all()]
        self.assertEqual(
            set(names),
            set(['charlie', 'huey', 'mickey', 'zaizee']))

        # The columns have not changed.
        self.assertEqual(table.columns, ['id', 'name'])

        # No rows are inserted because no column overlap between `user` and the
        # provided data.
        buf.seek(0)
        count = self.dataset.thaw('user', 'csv', file_obj=buf, strict=True)
        self.assertEqual(count, 0)

        # Create a new table and load all data into it.
        table = self.dataset['more_people']

        # All rows and columns will be inserted.
        buf.seek(0)
        count = self.dataset.thaw('more_people', 'csv', file_obj=buf)
        self.assertEqual(count, 3)

        self.assertEqual(
            set(table.columns),
            set(['id', 'name', 'bar', 'foo']))
        self.assertEqual(sorted(table.all(), key=lambda row: row['id']), [
            {'id': 1, 'name': 'zaizee', 'foo': '1', 'bar': ''},
            {'id': 2, 'name': 'huey', 'foo': '2', 'bar': 'foo'},
            {'id': 3, 'name': 'mickey', 'foo': '3', 'bar': 'baze'},
        ])

    def test_table_thaw(self):
        table = self.dataset['people']
        data = json.dumps([{'name': 'charlie'}, {'name': 'huey', 'color': 'white'}])
        self.assertEqual(table.thaw(file_obj=StringIO(data), format='json'), 2)
        self.assertEqual(list(table.all()), [
            {'id': 1, 'name': 'charlie', 'color': None},
            {'id': 2, 'name': 'huey', 'color': 'white'},
        ])

    def test_creating_tables(self):
        new_table = self.dataset['new_table']
        new_table.insert(data='foo')

        ref2 = self.dataset['new_table']
        self.assertEqual(list(ref2.all()), [{'id': 1, 'data': 'foo'}])


@requires_postgresql
class TestDataSetPostgresql(ModelTestCase):
    def test_freeze_thaw(self):
        for table in ('ds1', 'ds2'):
            self.execute('DROP TABLE IF EXISTS %s' % table)
            self.execute('CREATE TABLE %s (id SERIAL PRIMARY KEY, '
                         'data BYTEA, doc JSONB, tags TEXT[])' % table)
        try:
            dataset = DataSet(self.database)
            dataset['ds1'].insert(data=b'\xff\x00', doc={'k': [1, None]},
                                  tags=['a,b', 'c'])
            for fmt in ('csv', 'json'):
                buf = StringIO()
                dataset['ds1'].freeze(format=fmt, file_obj=buf)
                buf.seek(0)
                dataset['ds2'].delete()
                dataset['ds2'].thaw(format=fmt, file_obj=buf)
                row = dataset['ds2'].find_one()
                self.assertEqual(bytes(row['data']), b'\xff\x00')
                self.assertEqual(row['doc'], {'k': [1, None]})
                self.assertEqual(row['tags'], ['a,b', 'c'])
        finally:
            for table in ('ds1', 'ds2'):
                self.execute('DROP TABLE IF EXISTS %s' % table)
