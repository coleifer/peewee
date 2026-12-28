import datetime
import operator
import threading
import uuid

from peewee import *
from playhouse.shortcuts import *

from .base import BaseTestCase
from .base import DatabaseTestCase
from .base import ModelTestCase
from .base import TestModel
from .base import db_loader
from .base import get_in_memory_db
from .base import requires_models
from .base import requires_mysql
from .base_models import Category


class User(TestModel):
    username = TextField()

    @property
    def name_hash(self):
        return sum(map(ord, self.username)) % 10

    def name_upper(self):
        return self.username.upper()

class Tweet(TestModel):
    user = ForeignKeyField(User, backref='tweets')
    content = TextField()

class Tag(TestModel):
    tag = TextField()

class TweetTag(TestModel):
    tweet = ForeignKeyField(Tweet)
    tag = ForeignKeyField(Tag)

    class Meta:
        primary_key = CompositeKey('tweet', 'tag')

class LP(TestModel):
    name = CharField()

class LC(TestModel):
    name = CharField(primary_key=True)
    parent = ForeignKeyField(LP, lazy_load=False)

class Owner(TestModel):
    name = TextField()

class Label(TestModel):
    label = TextField()

class Gallery(TestModel):
    name = TextField()
    labels = ManyToManyField(Label, backref='galleries')
    owner = ForeignKeyField(Owner, backref='galleries')

GalleryLabel = Gallery.labels.through_model

class Student(TestModel):
    name = TextField()

StudentCourseProxy = DeferredThroughModel()

class Course(TestModel):
    name = TextField()
    students = ManyToManyField(Student, through_model=StudentCourseProxy,
                               backref='courses')

class StudentCourse(TestModel):
    student = ForeignKeyField(Student)
    course = ForeignKeyField(Course)

StudentCourseProxy.set_model(StudentCourse)

class Host(TestModel):
    name = TextField()

class Service(TestModel):
    host = ForeignKeyField(Host, backref='services')
    name = TextField()

class Device(TestModel):
    host = ForeignKeyField(Host, backref='+')
    name = TextField()

class Basket(TestModel):
    id = IntegerField(primary_key=True)

class Item(TestModel):
    id = IntegerField(primary_key=True)
    basket = ForeignKeyField(Basket)


class NodeTag(TestModel):
    tag = TextField()

class Node(TestModel):
    name = TextField()
    tag = ForeignKeyField(NodeTag)
    parent = ForeignKeyField('self', null=True, backref='children')


class TestModelToDict(ModelTestCase):
    requires = [User, Tweet, Tag, TweetTag]

    def setUp(self):
        super(TestModelToDict, self).setUp()
        self.user = User.create(username='peewee')

    @requires_models(Node, NodeTag)
    def test_self_referential(self):
        a, b = [NodeTag.create(tag=tag) for tag in 'ab']
        root = Node.create(name='root', tag=a)
        n1 = Node.create(name='n1', parent=root, tag=a)
        n2 = Node.create(name='n2', parent=root, tag=b)
        Parent = Node.alias('parent')
        ParentTag = NodeTag.alias('parent_tag')

        def assertSerialization(n, expected):
            obj = (Node
                   .select(Node, NodeTag, Parent, ParentTag)
                   .join_from(Node, NodeTag, JOIN.LEFT_OUTER)
                   .join_from(Node, Parent, JOIN.LEFT_OUTER)
                   .join_from(Parent, ParentTag, JOIN.LEFT_OUTER)
                   .where(Node.name == n)
                   .first())

            self.assertEqual(model_to_dict(obj, recurse=True), expected)

        assertSerialization('n1', {
            'id': n1.id,
            'name': 'n1',
            'parent': {'id': root.id, 'name': 'root',
                       'tag': {'id': a.id, 'tag': 'a'}},
            'tag': {'id': a.id, 'tag': 'a'}})
        assertSerialization('n2', {
            'id': n2.id,
            'name': 'n2',
            'parent': {'id': root.id, 'name': 'root',
                       'tag': {'id': a.id, 'tag': 'a'}},
            'tag': {'id': b.id, 'tag': 'b'}})
        assertSerialization('root', {
            'id': root.id,
            'name': 'root',
            'parent': None,
            'tag': {'id': a.id, 'tag': 'a'}})

    def test_simple(self):
        with self.assertQueryCount(0):
            self.assertEqual(model_to_dict(self.user), {
                'id': self.user.id,
                'username': 'peewee'})

    def test_unsaved_foreign_key(self):
        tweet = Tweet(user=User(username='new'), content='t1')
        with self.assertQueryCount(0):
            self.assertEqual(model_to_dict(tweet)['user'], {
                'id': None, 'username': 'new'})

    def test_simple_recurse(self):
        tweet = Tweet.create(user=self.user, content='t1')
        with self.assertQueryCount(0):
            self.assertEqual(model_to_dict(tweet), {
                'id': tweet.id,
                'content': tweet.content,
                'user': {
                    'id': self.user.id,
                    'username': 'peewee'}})

        with self.assertQueryCount(0):
            self.assertEqual(model_to_dict(tweet, recurse=False), {
                'id': tweet.id,
                'content': tweet.content,
                'user': self.user.id})

    def test_simple_backref(self):
        with self.assertQueryCount(1):
            self.assertEqual(model_to_dict(self.user, backrefs=True), {
                'id': self.user.id,
                'tweets': [],
                'username': 'peewee'})

        tweet = Tweet.create(user=self.user, content='t0')

        # Two queries, one for tweets, one for tweet-tags.
        with self.assertQueryCount(2):
            self.assertEqual(model_to_dict(self.user, backrefs=True), {
                'id': self.user.id,
                'username': 'peewee',
                'tweets': [{'id': tweet.id, 'content': 't0',
                            'tweettag_set': []}]})

    def test_recurse_and_backrefs(self):
        tweet = Tweet.create(user=self.user, content='t0')
        with self.assertQueryCount(1):
            self.assertEqual(model_to_dict(tweet, backrefs=True), {
                'id': tweet.id,
                'content': 't0',
                'tweettag_set': [],
                'user': {'id': self.user.id, 'username': 'peewee'}})

    @requires_models(LP, LC)
    def test_no_lazy_load(self):
        lp = LP.create(name='lp')
        l1 = LC.create(name='l1', parent=lp)
        l2 = LC.create(name='l2', parent=lp.id)

        with self.assertQueryCount(0):
            self.assertEqual(model_to_dict(l1, recurse=True), {
                'name': 'l1', 'parent': lp.id})
            self.assertEqual(model_to_dict(l2, recurse=True), {
                'name': 'l2', 'parent': lp.id})

    @requires_models(Category)
    def test_recursive_fk(self):
        root = Category.create(name='root')
        child = Category.create(name='child', parent=root)
        grandchild = Category.create(name='grandchild', parent=child)

        with self.assertQueryCount(0):
            for recurse in (True, False):
                self.assertEqual(model_to_dict(root, recurse=recurse), {
                    'name': 'root',
                    'parent': None})

        with self.assertQueryCount(1):
            self.assertEqual(model_to_dict(root, backrefs=True), {
                'name': 'root',
                'parent': None,
                'children': [{'name': 'child'}]})

        with self.assertQueryCount(1):
            self.assertEqual(model_to_dict(root, backrefs=True), {
                'name': 'root',
                'parent': None,
                'children': [{'name': 'child'}]})

        with self.assertQueryCount(1):
            self.assertEqual(model_to_dict(child, backrefs=True), {
                'name': 'child',
                'parent': {'name': 'root'},
                'children': [{'name': 'grandchild'}]})

        with self.assertQueryCount(0):
            self.assertEqual(model_to_dict(child, backrefs=False), {
                'name': 'child',
                'parent': {'name': 'root'}})

    def test_manytomany(self):
        tweet = Tweet.create(user=self.user, content='t0')
        tag1 = Tag.create(tag='t1')
        tag2 = Tag.create(tag='t2')
        Tag.create(tag='tx')
        TweetTag.create(tweet=tweet, tag=tag1)
        TweetTag.create(tweet=tweet, tag=tag2)

        with self.assertQueryCount(4):
            self.assertEqual(model_to_dict(self.user, backrefs=True), {
                'id': self.user.id,
                'username': 'peewee',
                'tweets': [{
                    'id': tweet.id,
                    'content': 't0',
                    'tweettag_set': [
                        {'tag': {'id': tag1.id, 'tag': 't1'}},
                        {'tag': {'id': tag2.id, 'tag': 't2'}}]}]})

    @requires_models(Label, Gallery, GalleryLabel, Owner)
    def test_manytomany_field(self):
        data = (
            ('charlie', 'family', ('nuggie', 'bearbe')),
            ('charlie', 'pets', ('huey', 'zaizee', 'beanie')),
            ('peewee', 'misc', ('nuggie', 'huey')))
        for owner_name, gallery, labels in data:
            owner, _ = Owner.get_or_create(name=owner_name)
            gallery = Gallery.create(name=gallery, owner=owner)
            label_objects = [Label.get_or_create(label=l)[0] for l in labels]
            gallery.labels.add(label_objects)

        query = (Gallery
                 .select(Gallery, Owner)
                 .join(Owner)
                 .switch(Gallery)
                 .join(GalleryLabel)
                 .join(Label)
                 .where(Label.label == 'nuggie')
                 .order_by(Gallery.id))
        rows = [model_to_dict(gallery, backrefs=True, manytomany=True)
                for gallery in query]
        gid = dict(Gallery.select(Gallery.name, Gallery.id).tuples())
        oid = dict(Owner.select(Owner.name, Owner.id).tuples())
        lid = dict(Label.select(Label.label, Label.id).tuples())
        self.assertEqual(rows, [
            {
                'id': gid['family'],
                'name': 'family',
                'owner': {'id': oid['charlie'], 'name': 'charlie'},
                'labels': [{'id': lid['nuggie'], 'label': 'nuggie'},
                           {'id': lid['bearbe'], 'label': 'bearbe'}],
            },
            {
                'id': gid['misc'],
                'name': 'misc',
                'owner': {'id': oid['peewee'], 'name': 'peewee'},
                'labels': [{'id': lid['nuggie'], 'label': 'nuggie'},
                           {'id': lid['huey'], 'label': 'huey'}],
            }])

    @requires_models(Student, Course, StudentCourse)
    def test_manytomany_only_exclude(self):
        s = Student.create(name='huey')
        c = Course.create(name='math')
        StudentCourse.create(student=s, course=c)

        data = model_to_dict(s, manytomany=True, exclude=[Student.courses])
        self.assertTrue('courses' not in data)

        data = model_to_dict(s, manytomany=True,
                             only=[Student.name, Student.courses])
        self.assertTrue('courses' in data)
        self.assertEqual(data['name'], 'huey')

    @requires_models(Student, Course, StudentCourse)
    def test_manytomany_deferred(self):
        data = (
            ('s1', ('ca', 'cb', 'cc')),
            ('s2', ('cb', 'cd')),
            ('s3', ()))
        c, s = {}, {}
        for student, courses in data:
            s[student] = Student.create(name=student)
            for course in courses:
                if course not in c:
                    c[course] = Course.create(name=course)
                StudentCourse.create(student=s[student], course=c[course])

        query = Student.select().order_by(Student.name)
        data = []
        for user in query:
            user_dict = model_to_dict(user, manytomany=True)
            user_dict['courses'].sort(key=operator.itemgetter('id'))
            data.append(user_dict)

        self.assertEqual(data, [
            {'id': s['s1'].id, 'name': 's1', 'courses': [
                {'id': c['ca'].id, 'name': 'ca'},
                {'id': c['cb'].id, 'name': 'cb'},
                {'id': c['cc'].id, 'name': 'cc'}]},
            {'id': s['s2'].id, 'name': 's2', 'courses': [
                {'id': c['cb'].id, 'name': 'cb'},
                {'id': c['cd'].id, 'name': 'cd'}]},
            {'id': s['s3'].id, 'name': 's3', 'courses': []}])

        query = Course.select().order_by(Course.name)
        data = []
        for course in query:
            course_dict = model_to_dict(course, manytomany=True)
            course_dict['students'].sort(key=operator.itemgetter('id'))
            data.append(course_dict)

        self.assertEqual(data, [
            {'id': c['ca'].id, 'name': 'ca', 'students': [
                {'id': s['s1'].id, 'name': 's1'}]},
            {'id': c['cb'].id, 'name': 'cb', 'students': [
                {'id': s['s1'].id, 'name': 's1'},
                {'id': s['s2'].id, 'name': 's2'}]},
            {'id': c['cc'].id, 'name': 'cc', 'students': [
                {'id': s['s1'].id, 'name': 's1'}]},
            {'id': c['cd'].id, 'name': 'cd', 'students': [
                {'id': s['s2'].id, 'name': 's2'}]}])

    def test_recurse_max_depth(self):
        t0, t1, t2 = [Tweet.create(user=self.user, content='t%s' % i)
                      for i in range(3)]
        tag0, tag1 = [Tag.create(tag=t) for t in ['tag0', 'tag1']]
        TweetTag.create(tweet=t0, tag=tag0)
        TweetTag.create(tweet=t0, tag=tag1)
        TweetTag.create(tweet=t1, tag=tag1)

        data = model_to_dict(self.user, recurse=True, backrefs=True)
        self.assertEqual(data, {
            'id': self.user.id,
            'username': 'peewee',
            'tweets': [
                {'id': t0.id, 'content': 't0', 'tweettag_set': [
                    {'tag': {'tag': 'tag0', 'id': tag0.id}},
                    {'tag': {'tag': 'tag1', 'id': tag1.id}},
                ]},
                {'id': t1.id, 'content': 't1', 'tweettag_set': [
                    {'tag': {'tag': 'tag1', 'id': tag1.id}},
                ]},
                {'id': t2.id, 'content': 't2', 'tweettag_set': []},
            ]})

        data = model_to_dict(self.user, recurse=True, backrefs=True,
                             max_depth=2)
        self.assertEqual(data, {
            'id': self.user.id,
            'username': 'peewee',
            'tweets': [
                {'id': t0.id, 'content': 't0', 'tweettag_set': [
                    {'tag': tag0.id}, {'tag': tag1.id},
                ]},
                {'id': t1.id, 'content': 't1', 'tweettag_set': [
                    {'tag': tag1.id},
                ]},
                {'id': t2.id, 'content': 't2', 'tweettag_set': []},
            ]})

        data = model_to_dict(self.user, recurse=True, backrefs=True,
                             max_depth=1)
        self.assertEqual(data, {
            'id': self.user.id,
            'username': 'peewee',
            'tweets': [
                {'id': t0.id, 'content': 't0'},
                {'id': t1.id, 'content': 't1'},
                {'id': t2.id, 'content': 't2'}]})

        self.assertEqual(model_to_dict(self.user, recurse=True, backrefs=True,
                                       max_depth=0),
                         {'id': self.user.id, 'username': 'peewee'})

    def test_only(self):
        username_dict = {'username': 'peewee'}
        self.assertEqual(model_to_dict(self.user, only=[User.username]),
                         username_dict)

        self.assertEqual(
            model_to_dict(self.user, backrefs=True, only=[User.username]),
            username_dict)

        tweet = Tweet.create(user=self.user, content='t0')
        tweet_dict = {'content': 't0', 'user': {'username': 'peewee'}}
        field_list = [Tweet.content, Tweet.user, User.username]
        self.assertEqual(model_to_dict(tweet, only=field_list),
                         tweet_dict)
        self.assertEqual(model_to_dict(tweet, backrefs=True, only=field_list),
                         tweet_dict)

        tweet_dict['user'] = self.user.id
        self.assertEqual(model_to_dict(tweet, backrefs=True, recurse=False,
                                       only=field_list),
                         tweet_dict)

    def test_exclude(self):
        self.assertEqual(model_to_dict(self.user, exclude=[User.id]),
                         {'username': 'peewee'})

        # Exclude the foreign key using FK field and backref.
        self.assertEqual(model_to_dict(self.user, backrefs=True,
                                       exclude=[User.id, Tweet.user]),
                         {'username': 'peewee'})
        self.assertEqual(model_to_dict(self.user, backrefs=True,
                                       exclude=[User.id, User.tweets]),
                         {'username': 'peewee'})

        tweet = Tweet.create(user=self.user, content='t0')
        fields = [Tweet.tweettag_set, Tweet.id, Tweet.user]
        self.assertEqual(model_to_dict(tweet, backrefs=True, exclude=fields),
                         {'content': 't0'})
        fields[-1] = User.id
        self.assertEqual(model_to_dict(tweet, backrefs=True, exclude=fields),
                         {'content': 't0', 'user': {'username': 'peewee'}})

    def test_extra_attrs(self):
        with self.assertQueryCount(0):
            extra = ['name_hash']
            self.assertEqual(model_to_dict(self.user, extra_attrs=extra), {
                'id': self.user.id,
                'username': 'peewee',
                'name_hash': 5})

        # A method is called, and its return value used.
        with self.assertQueryCount(0):
            extra = ['name_upper']
            self.assertEqual(model_to_dict(self.user, extra_attrs=extra), {
                'id': self.user.id,
                'username': 'peewee',
                'name_upper': 'PEEWEE'})

        with self.assertQueryCount(0):
            self.assertRaises(AttributeError, model_to_dict, self.user,
                              extra_attrs=['xx'])

    def test_fields_from_query(self):
        User.delete().execute()
        for i in range(3):
            user = User.create(username='u%d' % i)
            for x in range(i + 1):
                Tweet.create(user=user, content='%s-%s' % (user.username, x))

        query = (User
                 .select(User.username, fn.COUNT(Tweet.id).alias('ct'))
                 .join(Tweet, JOIN.LEFT_OUTER)
                 .group_by(User.username)
                 .order_by(User.username))
        with self.assertQueryCount(1):
            u0, u1, u2 = list(query)
            self.assertEqual(model_to_dict(u0, fields_from_query=query), {
                'username': 'u0',
                'ct': 1})
            self.assertEqual(model_to_dict(u2, fields_from_query=query), {
                'username': 'u2',
                'ct': 3})

        query = (Tweet
                 .select(Tweet, User, SQL('1337').alias('magic'))
                 .join(User)
                 .order_by(Tweet.id)
                 .limit(1))
        with self.assertQueryCount(1):
            tweet, = query
            self.assertEqual(model_to_dict(tweet, fields_from_query=query), {
                'id': tweet.id,
                'content': 'u0-0',
                'magic': 1337,
                'user': {'id': tweet.user_id, 'username': 'u0'}})

            self.assertEqual(model_to_dict(tweet, fields_from_query=query,
                                           exclude=[User.id, Tweet.id]),
                             {'magic': 1337, 'content': 'u0-0',
                              'user': {'username': 'u0'}})

    def test_fields_from_query_alias(self):
        q = User.select(User.username.alias('name'))
        res = q[0]
        self.assertEqual(model_to_dict(res, fields_from_query=q),
                         {'name': 'peewee'})

        UA = User.alias()
        q = UA.select(UA.username.alias('name'))
        res = q[0]
        self.assertEqual(model_to_dict(res, fields_from_query=q),
                         {'name': 'peewee'})

    def test_only_backref(self):
        for i in range(3):
            Tweet.create(user=self.user, content=str(i))

        data = model_to_dict(self.user, backrefs=True, only=[
            User.username,
            User.tweets,
            Tweet.content])
        if 'tweets' in data:
            data['tweets'].sort(key=lambda t: t['content'])
        self.assertEqual(data, {
            'username': 'peewee',
            'tweets': [
                {'content': '0'},
                {'content': '1'},
                {'content': '2'}]})

    @requires_models(Host, Service, Device)
    def test_model_to_dict_disabled_backref(self):
        host = Host.create(name='pi')
        Device.create(host=host, name='raspberry pi')
        ssh = Service.create(host=host, name='ssh')
        vpn = Service.create(host=host, name='vpn')

        data = model_to_dict(host, recurse=True, backrefs=True)
        services = sorted(data.pop('services'), key=operator.itemgetter('id'))
        self.assertEqual(data, {'id': host.id, 'name': 'pi'})
        self.assertEqual(services, [
            {'id': ssh.id, 'name': 'ssh'},
            {'id': vpn.id, 'name': 'vpn'}])

    @requires_models(Basket, Item)
    def test_empty_vs_null_fk(self):
        b = Basket.create(id=0)
        i = Item.create(id=0, basket=b)

        data = model_to_dict(i)
        self.assertEqual(data, {'id': 0, 'basket': {'id': 0}})

        data = model_to_dict(i, recurse=False)
        self.assertEqual(data, {'id': 0, 'basket': 0})


class ATree(TestModel):
    name = TextField()
    parent = ForeignKeyField('self', null=True, backref='children')


class TestModelToDictAlias(ModelTestCase):
    requires = [ATree]

    def test_fields_from_alias_query(self):
        root = ATree.create(name='root')
        child = ATree.create(name='child', parent=root)

        A = ATree.alias()
        query = A.select(A.name).where(A.id == child.id)
        self.assertEqual(model_to_dict(query.get(), fields_from_query=query),
                         {'name': 'child'})

        # Columns of a joined alias do not belong to the model.
        query = (ATree
                 .select(ATree.id, A.name)
                 .join(A, on=(ATree.parent == A.id)))
        self.assertEqual(model_to_dict(query.get(), fields_from_query=query),
                         {'id': child.id})


class TestDictToModel(ModelTestCase):
    requires = [User, Tweet, Tag, TweetTag]

    def setUp(self):
        super(TestDictToModel, self).setUp()
        self.user = User.create(username='peewee')

    def test_simple(self):
        data = {'username': 'peewee', 'id': self.user.id}
        inst = dict_to_model(User, data)
        self.assertTrue(isinstance(inst, User))
        self.assertEqual(inst.username, 'peewee')
        self.assertEqual(inst.id, self.user.id)

    def test_update_null_backref(self):
        # Must not be mistaken for the parent, which is the same foreign-key.
        node = Node(id=2, parent=1)
        for value in (None, []):
            update_model_from_dict(node, {'children': value})
            self.assertEqual(node.__data__['parent'], 1)
            self.assertEqual(node.children, [])

    @requires_models(Owner, Label, Gallery, GalleryLabel)
    def test_update_manytomany(self):
        # Assigning to a many-to-many writes to the database, so it is refused.
        gallery = Gallery.create(name='g', owner=Owner.create(name='o'))
        label = Label.create(label='l')
        gallery.labels.add(label)

        for ignore_unknown in (False, True):
            self.assertRaises(AttributeError, update_model_from_dict, gallery,
                              {'labels': []}, ignore_unknown)
            self.assertRaises(AttributeError, update_model_from_dict, label,
                              {'galleries': []}, ignore_unknown)
        self.assertEqual([l.label for l in gallery.labels], ['l'])

    def test_update_unloaded_foreign_key(self):
        # The nested dict updates the linked user, whether or not it is loaded.
        Tweet.create(user=self.user, content='t1')
        for query in (Tweet.select(), Tweet.select(Tweet, User).join(User)):
            tweet = query.get()
            with self.assertQueryCount(0):
                update_model_from_dict(tweet, {'user': {'username': 'new'}})
                self.assertEqual(tweet.user_id, self.user.id)
                self.assertEqual(tweet.user.id, self.user.id)
                self.assertEqual(tweet.user.username, 'new')

    def test_update_model_from_dict(self):
        data = {'content': 'tweet', 'user': {'username': 'zaizee'}}
        with self.assertQueryCount(0):
            user = User(id=3, username='orig')
            tweet = Tweet(id=4, content='orig', user=user)

            obj = update_model_from_dict(tweet, data)

        self.assertEqual(obj.id, 4)
        self.assertEqual(obj.content, 'tweet')
        self.assertEqual(obj.user.id, 3)
        self.assertEqual(obj.user.username, 'zaizee')

    def test_related(self):
        data = {
            'id': 2,
            'content': 'tweet-1',
            'user': {'id': self.user.id, 'username': 'peewee'}}

        with self.assertQueryCount(0):
            inst = dict_to_model(Tweet, data)
            self.assertTrue(isinstance(inst, Tweet))
            self.assertEqual(inst.id, 2)
            self.assertEqual(inst.content, 'tweet-1')
            self.assertTrue(isinstance(inst.user, User))
            self.assertEqual(inst.user.id, self.user.id)
            self.assertEqual(inst.user.username, 'peewee')

        data['user'] = self.user.id

        with self.assertQueryCount(0):
            inst = dict_to_model(Tweet, data)

        with self.assertQueryCount(1):
            self.assertEqual(inst.user, self.user)

    def test_backrefs(self):
        data = {
            'id': self.user.id,
            'username': 'peewee',
            'tweets': [
                {'id': 1, 'content': 't1'},
                {'id': 2, 'content': 't2'},
            ]}

        with self.assertQueryCount(0):
            inst = dict_to_model(User, data)
            self.assertEqual(inst.id, self.user.id)
            self.assertEqual(inst.username, 'peewee')
            self.assertTrue(isinstance(inst.tweets, list))

            t1, t2 = inst.tweets
            self.assertEqual(t1.id, 1)
            self.assertEqual(t1.content, 't1')
            self.assertEqual(t1.user, self.user)

            self.assertEqual(t2.id, 2)
            self.assertEqual(t2.content, 't2')
            self.assertEqual(t2.user, self.user)

    def test_unknown_attributes(self):
        data = {
            'id': self.user.id,
            'username': 'peewee',
            'xx': 'does not exist'}
        self.assertRaises(AttributeError, dict_to_model, User, data)

        inst = dict_to_model(User, data, ignore_unknown=True)
        self.assertEqual(inst.xx, 'does not exist')

    def test_ignore_id_attribute(self):
        class Register(Model):
            key = CharField(primary_key=True)

        data = {'id': 100, 'key': 'k1'}
        self.assertRaises(AttributeError, dict_to_model, Register, data)

        inst = dict_to_model(Register, data, ignore_unknown=True)
        self.assertEqual(inst.__data__, {'key': 'k1'})

        class Base(Model):
            class Meta:
                primary_key = False

        class Register2(Model):
            key = CharField(primary_key=True)

        self.assertRaises(AttributeError, dict_to_model, Register2, data)

        inst = dict_to_model(Register2, data, ignore_unknown=True)
        self.assertEqual(inst.__data__, {'key': 'k1'})


class ReconnectMySQLDatabase(ReconnectMixin, MySQLDatabase):
    def cursor(self, named_cursor=None):
        cursor = super(ReconnectMySQLDatabase, self).cursor(named_cursor)

        # The first (0th) query fails, as do all queries after the 2nd (1st).
        if self._query_counter != 1:
            exc = self._reconnect_exc
            def _fake_execute(self, *args):
                raise exc
            cursor.execute = _fake_execute
        self._query_counter += 1
        return cursor

    def close(self):
        self._close_counter += 1
        return super(ReconnectMySQLDatabase, self).close()

    def _reset_mock(self):
        self._close_counter = 0
        self._query_counter = 0
        self._reconnect_exc = OperationalError('2006')


@requires_mysql
class TestReconnectMixin(DatabaseTestCase):
    database = db_loader('mysql', db_class=ReconnectMySQLDatabase)

    def test_reconnect_mixin_execute_sql(self):
        # Verify initial state.
        self.database._reset_mock()
        self.assertEqual(self.database._close_counter, 0)

        sql = 'select 1 + 1'
        curs = self.database.execute_sql(sql)
        self.assertEqual(curs.fetchone(), (2,))
        self.assertEqual(self.database._close_counter, 1)

        # Due to how we configured our mock, our queries are now failing and we
        # can verify a reconnect is occurring AND the exception is propagated.
        self.assertRaises(OperationalError, self.database.execute_sql, sql)
        self.assertEqual(self.database._close_counter, 2)

        # We reset the mock counters. The first query we execute will fail. The
        # second query will succeed (which happens automatically, thanks to the
        # retry logic).
        self.database._reset_mock()
        curs = self.database.execute_sql(sql)
        self.assertEqual(curs.fetchone(), (2,))
        self.assertEqual(self.database._close_counter, 1)


    def test_reconnect_mixin_interface_error(self):
        self.database._reset_mock()
        self.database._reconnect_exc = InterfaceError("(0, '')")

        curs = self.database.execute_sql('select 1 + 1')
        self.assertEqual(curs.fetchone(), (2,))
        self.assertEqual(self.database._close_counter, 1)

    def test_reconnect_mixin_error_case(self):
        # Error fragments match without regard to case.
        self.database._reset_mock()
        self.database._reconnect_exc = OperationalError(
            'MySQL Connection not available.')

        curs = self.database.execute_sql('select 1 + 1')
        self.assertEqual(curs.fetchone(), (2,))
        self.assertEqual(self.database._close_counter, 1)

    def test_reconnect_mixin_begin(self):
        # Verify initial state.
        self.database._reset_mock()
        self.assertEqual(self.database._close_counter, 0)

        with self.database.atomic():
            self.assertTrue(self.database.in_transaction())
            self.assertEqual(self.database._close_counter, 1)
            # Prepare mock for commit call
            self.database._query_counter = 1

        # Due to how we configured our mock, our queries are now failing and we
        # can verify a reconnect is occurring AND the exception is propagated.
        self.assertRaises(OperationalError, self.database.atomic().__enter__)
        self.assertEqual(self.database._close_counter, 2)
        self.assertFalse(self.database.in_transaction())

        # We reset the mock counters. The first query we execute will fail. The
        # second query will succeed (which happens automatically, thanks to the
        # retry logic).
        self.database._reset_mock()
        with self.database.atomic():
            self.assertTrue(self.database.in_transaction())
            self.assertEqual(self.database._close_counter, 1)

            # Do not reconnect when nesting transactions
            self.assertRaises(OperationalError,
                              self.database.atomic().__enter__)
            self.assertEqual(self.database._close_counter, 1)

            # Prepare mock for commit call
            self.database._query_counter = 1
        self.assertFalse(self.database.in_transaction())


class MMA(TestModel):
    key = TextField()
    value = IntegerField()

class MMB(TestModel):
    key = TextField()

class MMC(TestModel):
    key = TextField()
    value = IntegerField()
    misc = TextField(null=True)

class MMD(TestModel):
    key = TextField()
    value = IntegerField(default=0)


class TestResolveMultiModelQuery(ModelTestCase):
    requires = [MMA, MMB, MMC, MMD]

    def test_unselected_defaults(self):
        # A default for a column that was not selected must not be saved.
        MMD.create(key='k1', value=5)
        query = MMD.select(MMD.id, MMD.key) | MMB.select(MMB.id, MMB.key)
        obj, = resolve_multimodel_query(query)
        obj.key = 'k2'
        obj.save()

        obj = MMD.get()
        self.assertEqual((obj.key, obj.value), ('k2', 5))

    def test_reuse_member(self):
        MMA.create(key='k1', value=1)
        mma = MMA.select(MMA.key)
        query = (mma | MMB.select(MMB.key)) | (mma | MMC.select(MMC.key))
        for _ in range(2):
            obj, = resolve_multimodel_query(query)
            self.assertEqual((type(obj), obj.key), (MMA, 'k1'))
        self.assertEqual(list(mma.tuples()), [('k1',)])

    def test_resolve_multimodel_query(self):
        MMA.insert_many([('k0', 0), ('k1', 1)]).execute()
        MMB.insert_many([('k10',), ('k11',)]).execute()
        MMC.insert_many([('k20', 20, 'a'), ('k21', 21, 'b')]).execute()

        mma = MMA.select(MMA.key, MMA.value)
        mmb = MMB.select(MMB.key, Value(99).alias('value'))
        mmc = MMC.select(MMC.key, MMC.value)
        query = (mma | mmb | mmc).order_by(SQL('1'))
        data = [obj for obj in resolve_multimodel_query(query)]

        expected = [
            MMA(key='k0', value=0), MMA(key='k1', value=1),
            MMB(key='k10', value=99), MMB(key='k11', value=99),
            MMC(key='k20', value=20), MMC(key='k21', value=21)]
        self.assertEqual(len(data), len(expected))

        for row, exp_row in zip(data, expected):
            self.assertEqual(row.__class__, exp_row.__class__)
            self.assertEqual(row.key, exp_row.key)
            self.assertEqual(row.value, exp_row.value)


ts_database = get_in_memory_db()

class TSBase(Model):
    class Meta:
        database = ts_database
        model_metadata_class = ThreadSafeDatabaseMetadata

class TSReg(TSBase):
    key = TextField()

class TSTable(TSBase):
    key = TextField()

class TestThreadSafeDatabaseMetadata(BaseTestCase):
    def setUp(self):
        super(TestThreadSafeDatabaseMetadata, self).setUp()
        ts_database.create_tables([TSReg])

    def test_threadsafe_database_metadata(self):
        self.assertTrue(isinstance(TSReg._meta, ThreadSafeDatabaseMetadata))
        self.assertEqual(TSReg._meta.database, ts_database)

        t1 = TSReg.create(key='k1')
        t1_db = TSReg.get(TSReg.key == 'k1')
        self.assertEqual(t1.id, t1_db.id)

    def test_swap_database(self):
        d1 = get_in_memory_db()
        d2 = get_in_memory_db()

        class M(TSBase):
            pass

        def swap_db():
            self.assertEqual(M._meta.database, ts_database)
            d1.bind([M])
            self.assertEqual(M._meta.database, d1)
            with d2.bind_ctx([M]):
                self.assertEqual(M._meta.database, d2)
            self.assertEqual(M._meta.database, d1)

        self.assertEqual(M._meta.database, ts_database)

        # From a separate thread, swap the database and verify it works
        # correctly.
        t = threading.Thread(target=swap_db)
        t.start() ; t.join()

        # In the main thread the original database has not been altered.
        self.assertEqual(M._meta.database, ts_database)

    def test_schema_manager_database(self):
        primary, replica = get_in_memory_db(), get_in_memory_db()
        for database in (primary, replica):
            with database.bind_ctx([TSTable]):
                TSTable.create_table()

        def bind_replica():
            replica.bind([TSTable])
            self.assertTrue(TSTable._schema.database is replica)

        with primary.bind_ctx([TSTable]):
            t = threading.Thread(target=bind_replica)
            t.start() ; t.join()

            # Only the table in the main thread's database is dropped.
            TSTable.drop_table()

        self.assertEqual(primary.get_tables(), [])
        self.assertEqual(replica.get_tables(), ['tstable'])

    def test_table_changes(self):
        def assertTable(expected):
            sql, _ = TSTable.select(TSTable.key).sql()
            self.assertEqual(sql, 'SELECT "t1"."key" FROM %s AS "t1"' %
                             expected)

        assertTable('"tstable"')
        try:
            TSTable._meta.schema = 'main'
            assertTable('"main"."tstable"')
            TSTable._meta.set_table_name('foo')
            assertTable('"main"."foo"')
        finally:
            TSTable._meta.schema = None
            TSTable._meta.set_table_name('tstable')
        assertTable('"tstable"')

    def test_preserve_original_db(self):
        outputs = []
        d1 = get_in_memory_db()
        d2 = get_in_memory_db()

        class M(TSBase):
            class Meta:
                database = d1

        def swap_db():
            self.assertTrue(M._meta.database is d1)
            with d2.bind_ctx([M]):
                self.assertTrue(M._meta.database is d2)
            self.assertTrue(M._meta.database is d1)
            d2.bind([M])  # Now bind to d2 and leave it bound.
            self.assertTrue(M._meta.database is d2)

        # From a separate thread, swap the database and verify it works
        # correctly.
        threads = [threading.Thread(target=swap_db) for _ in range(20)]
        for t in threads: t.start()
        for t in threads: t.join()

        # In the main thread the original database has not been altered.
        self.assertTrue(M._meta.database is d1)


class TestThreadSafeMetaRegression(ModelTestCase):
    def test_thread_safe_meta(self):
        d1 = get_in_memory_db()
        d2 = get_in_memory_db()

        class Meta:
            database = d1
            model_metadata_class = ThreadSafeDatabaseMetadata
        attrs = {'Meta': Meta}
        for i in range(1, 30):
            attrs['f%d' % i] = IntegerField()
        M = type('M', (TestModel,), attrs)

        sql = ('SELECT "t1"."f1", "t1"."f2", "t1"."f3", "t1"."f4" '
               'FROM "m" AS "t1"')
        query = M.select(M.f1, M.f2, M.f3, M.f4)

        def swap_db():
            for i in range(100):
                self.assertEqual(M._meta.database, d1)
                self.assertSQL(query, sql)
                with d2.bind_ctx([M]):
                    self.assertEqual(M._meta.database, d2)
                    self.assertSQL(query, sql)
                self.assertEqual(M._meta.database, d1)
                self.assertSQL(query, sql)

        # From a separate thread, swap the database and verify it works
        # correctly.
        threads = [threading.Thread(target=swap_db)
                   for i in range(10)]
        for t in threads: t.start()
        for t in threads: t.join()

        # In the main thread the original database has not been altered.
        self.assertEqual(M._meta.database, d1)
        self.assertSQL(query, sql)


class TIW(TestModel):
    key = CharField()
    value = IntegerField(default=0)
    extra = IntegerField(default=lambda: 1)


class TIWUser(TestModel):
    username = CharField(unique=True)


class TIWConv(TestModel):
    user = ForeignKeyField(TIWUser, field=TIWUser.username,
                           object_id_name='user_key')
    ts = TimestampField()
    uid = UUIDField(default=uuid.uuid4)
    ip = IPField()


class TestInsertWhereConversion(ModelTestCase):
    requires = [TIWUser, TIWConv]

    def test_insert_where_converts(self):
        # Values are stored as a regular INSERT would.
        user = TIWUser.create(username='u1')
        for key, value in (('user', user), (TIWConv.user, 'u1'),
                           ('user_key', 'u1')):
            data = {key: value, 'ip': '127.0.0.1'}
            self.assertEqual(insert_where(TIWConv, data).execute(), 1)
            self.assertEqual(data, {key: value, 'ip': '127.0.0.1'})

        for obj in TIWConv.select():
            self.assertEqual(obj.user_key, 'u1')
            self.assertEqual(obj.ip, '127.0.0.1')
            self.assertTrue(isinstance(obj.ts, datetime.datetime))
            self.assertTrue(isinstance(obj.uid, uuid.UUID))


class TestInsertWhere(ModelTestCase):
    requires = [User, Tweet, TIW]

    def test_insert_where(self):
        ua, ub = [User.create(username=n) for n in 'ab']

        def _insert_where(user, content):
            cond = (Tweet.select()
                    .where(Tweet.user == user, Tweet.content == content))
            where = ~fn.EXISTS(cond)
            iq = insert_where(Tweet, {
                Tweet.user: user,
                Tweet.content: content},
                where=where)
            return 1 if iq.execute() else 0

        self.assertEqual(_insert_where(ua, 't1'), 1)
        self.assertEqual(_insert_where(ua, 't2'), 1)
        self.assertEqual(_insert_where(ua, 't1'), 0)
        self.assertEqual(_insert_where(ua, 't2'), 0)
        self.assertEqual(_insert_where(ub, 't1'), 1)
        self.assertEqual(_insert_where(ub, 't2'), 1)

    def test_insert_where_defaults(self):
        TIW.create(key='k1', value=1, extra=2)
        def _insert_where(key):
            where = ~fn.EXISTS(TIW.select().where(TIW.key == key))
            iq = insert_where(TIW, {TIW.key: key}, where)
            return 1 if iq.execute() else 0

        self.assertEqual(_insert_where('k2'), 1)
        self.assertEqual(_insert_where('k1'), 0)
        self.assertEqual(_insert_where('k2'), 0)
        tiw = TIW.get(TIW.key == 'k2')
        self.assertEqual(tiw.value, 0)
        self.assertEqual(tiw.extra, 1)
