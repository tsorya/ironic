#    Licensed under the Apache License, Version 2.0 (the "License"); you may
#    not use this file except in compliance with the License. You may obtain
#    a copy of the License at
#
#         http://www.apache.org/licenses/LICENSE-2.0
#
#    Unless required by applicable law or agreed to in writing, software
#    distributed under the License is distributed on an "AS IS" BASIS, WITHOUT
#    WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied. See the
#    License for the specific language governing permissions and limitations
#    under the License.

import os
import shutil
import tempfile
from unittest import mock

from ironic.common import exception
from ironic.common import image_publisher
from ironic.common import utils
from ironic.tests.unit.db import base as db_base


class SwiftPublisherTestCase(db_base.DbTestCase):

    container = "test"
    publisher = image_publisher.SwiftPublisher(container, 42)

    def test__append_filename_param_without_qs(self):
        res = self.publisher._append_filename_param(
            'http://a.b/c', 'b.img')
        expected = 'http://a.b/c?filename=b.img'
        self.assertEqual(expected, res)

    def test__append_filename_param_with_qs(self):
        res = self.publisher._append_filename_param(
            'http://a.b/c?d=e&f=g', 'b.img')
        expected = 'http://a.b/c?d=e&f=g&filename=b.img'
        self.assertEqual(expected, res)

    def test__append_filename_param_with_filename(self):
        res = self.publisher._append_filename_param(
            'http://a.b/c?filename=bootme.img', 'b.img')
        expected = 'http://a.b/c?filename=bootme.img'
        self.assertEqual(expected, res)

    @mock.patch.object(image_publisher, 'swift', autospec=True)
    def test_publish(self, mock_swift):
        mock_swift_api = mock_swift.SwiftAPI.return_value
        mock_swift_api.__enter__.return_value = mock_swift_api
        mock_swift_api.get_temp_url.return_value = 'https://a.b/c.f?e=f'

        url = self.publisher.publish('file.iso', 'boot.iso')

        self.assertEqual(
            'https://a.b/c.f?e=f&filename=file.iso', url)

        mock_swift.SwiftAPI.assert_called_once_with()

        mock_swift_api.create_object.assert_called_once_with(
            mock.ANY, mock.ANY, mock.ANY, mock.ANY)

        mock_swift_api.get_temp_url.assert_called_once_with(
            mock.ANY, mock.ANY, mock.ANY)

        mock_swift_api.__exit__.assert_called_once()

    @mock.patch.object(image_publisher, 'swift', autospec=True)
    def test_unpublish(self, mock_swift):
        object_name = 'boot.iso'
        mock_swift_api = mock_swift.SwiftAPI.return_value
        mock_swift_api.__enter__.return_value = mock_swift_api

        self.publisher.unpublish(object_name)

        mock_swift.SwiftAPI.assert_called_once_with()

        mock_swift_api.delete_object.assert_called_once_with(
            self.container, object_name)

        mock_swift_api.__exit__.assert_called_once()


class LocalPublisherTestCase(db_base.DbTestCase):

    def setUp(self):
        super().setUp()
        self.config(http_url='http://localhost', group='deploy')
        self.publisher = image_publisher.LocalPublisher('redfish')

    @mock.patch.object(utils, 'execute', autospec=True)
    def test_publish_local_link(self, mock_execute):
        with tempfile.TemporaryDirectory() as tmp_dir:
            self.config(http_root=tmp_dir, group='deploy')
            source = os.path.join(tmp_dir, 'source.iso')
            with open(source, 'w') as source_file:
                source_file.write('image')
            publisher = image_publisher.LocalPublisher('redfish')

            url = publisher.publish(source, 'boot.iso')

            published = os.path.join(tmp_dir, 'redfish', 'boot.iso')
            self.assertEqual('http://localhost/redfish/boot.iso', url)
            self.assertEqual(os.stat(source).st_ino,
                             os.stat(published).st_ino)
            mock_execute.assert_called_once_with(
                '/usr/sbin/restorecon', '-i', '-R', 'v',
                os.path.join(tmp_dir, 'redfish'))

    @mock.patch.object(utils, 'execute', autospec=True)
    def test_publish_local_replaces_existing_image(self, mock_execute):
        with tempfile.TemporaryDirectory() as tmp_dir:
            self.config(http_root=tmp_dir, group='deploy')
            source = os.path.join(tmp_dir, 'source.iso')
            with open(source, 'w') as source_file:
                source_file.write('image')
            publisher = image_publisher.LocalPublisher('redfish')
            publisher.publish(source, 'boot.iso')

            # The destination is now a hardlink to the source. Publishing
            # again used to fail: the hardlink raised EEXIST and the copy
            # fallback tried to copy the file onto itself.
            publisher.publish(source, 'boot.iso')

            published = os.path.join(tmp_dir, 'redfish', 'boot.iso')
            self.assertTrue(os.path.exists(published))
            self.assertEqual(os.stat(source).st_ino,
                             os.stat(published).st_ino)

    @mock.patch.object(utils, 'execute', autospec=True)
    def test_publish_local_failed_replacement_preserves_existing(
            self, mock_execute):
        with tempfile.TemporaryDirectory() as tmp_dir:
            self.config(http_root=tmp_dir, group='deploy')
            source = os.path.join(tmp_dir, 'source.iso')
            with open(source, 'w') as source_file:
                source_file.write('old image')
            publisher = image_publisher.LocalPublisher('redfish')
            publisher.publish(source, 'boot.iso')
            published = os.path.join(tmp_dir, 'redfish', 'boot.iso')

            self.assertRaises(
                FileNotFoundError, publisher.publish,
                os.path.join(tmp_dir, 'missing.iso'), 'boot.iso')

            self.assertTrue(os.path.exists(published))
            with open(published) as published_file:
                self.assertEqual('old image', published_file.read())

    @mock.patch.object(utils, 'execute', autospec=True)
    def test_publish_local_replaces_with_different_image(
            self, mock_execute):
        with tempfile.TemporaryDirectory() as tmp_dir:
            self.config(http_root=tmp_dir, group='deploy')
            old_source = os.path.join(tmp_dir, 'old.iso')
            with open(old_source, 'w') as old_file:
                old_file.write('old image')
            publisher = image_publisher.LocalPublisher('redfish')
            publisher.publish(old_source, 'boot.iso')
            published = os.path.join(tmp_dir, 'redfish', 'boot.iso')

            new_source = os.path.join(tmp_dir, 'new.iso')
            with open(new_source, 'w') as new_file:
                new_file.write('new image')
            publisher.publish(new_source, 'boot.iso')

            with open(old_source) as old_file:
                self.assertEqual('old image', old_file.read())
            with open(published) as published_file:
                self.assertEqual('new image', published_file.read())
            self.assertEqual(os.stat(new_source).st_ino,
                             os.stat(published).st_ino)

    @mock.patch.object(utils, 'execute', autospec=True)
    def test_publish_local_source_is_destination(self, mock_execute):
        with tempfile.TemporaryDirectory() as tmp_dir:
            self.config(http_root=tmp_dir, group='deploy')
            publisher = image_publisher.LocalPublisher()
            published = os.path.join(tmp_dir, 'boot.iso')
            with open(published, 'w') as published_file:
                published_file.write('image')

            url = publisher.publish(published, 'boot.iso')

            self.assertEqual('http://localhost/boot.iso', url)
            self.assertTrue(os.path.exists(published))
            with open(published) as published_file:
                self.assertEqual('image', published_file.read())

    @mock.patch.object(utils, 'execute', autospec=True)
    def test_publish_local_link_no_restorecon(self, mock_execute):
        mock_execute.side_effect = FileNotFoundError
        with tempfile.TemporaryDirectory() as tmp_dir:
            self.config(http_root=tmp_dir, group='deploy')
            source = os.path.join(tmp_dir, 'source.iso')
            with open(source, 'w') as source_file:
                source_file.write('image')
            publisher = image_publisher.LocalPublisher('redfish')

            url = publisher.publish(source, 'boot.iso')

            self.assertEqual('http://localhost/redfish/boot.iso', url)
            self.assertTrue(os.path.exists(
                os.path.join(tmp_dir, 'redfish', 'boot.iso')))

    @mock.patch.object(utils, 'execute', autospec=True)
    def test_publish_external_ip(self, mock_execute):
        with tempfile.TemporaryDirectory() as tmp_dir:
            self.config(http_root=tmp_dir, group='deploy')
            self.config(external_http_url='http://non-local.host',
                        group='deploy')
            source = os.path.join(tmp_dir, 'source.iso')
            with open(source, 'w') as source_file:
                source_file.write('image')
            publisher = image_publisher.LocalPublisher(
                image_subdir='redfish')

            url = publisher.publish(source, 'boot.iso')

            self.assertEqual('http://non-local.host/redfish/boot.iso', url)

    @mock.patch.object(utils, 'execute', autospec=True)
    def test_publish_external_ip_node_override(self, mock_execute):
        with tempfile.TemporaryDirectory() as tmp_dir:
            self.config(http_root=tmp_dir, group='deploy')
            self.config(external_http_url='http://non-local.host',
                        group='deploy')
            source = os.path.join(tmp_dir, 'source.iso')
            with open(source, 'w') as source_file:
                source_file.write('image')
            publisher = image_publisher.LocalPublisher(
                image_subdir='redfish', root_url='http://node.override.url')

            url = publisher.publish(source, 'boot.iso')

            self.assertEqual('http://node.override.url/redfish/boot.iso', url)

    @mock.patch.object(os, 'link', autospec=True)
    def test_publish_local_copy(self, mock_link):
        mock_link.side_effect = OSError()
        with tempfile.TemporaryDirectory() as tmp_dir:
            self.config(http_root=tmp_dir, group='deploy')
            source = os.path.join(tmp_dir, 'source.iso')
            with open(source, 'w') as source_file:
                source_file.write('image')
            publisher = image_publisher.LocalPublisher('redfish')

            url = publisher.publish(source, 'boot.iso')

            published = os.path.join(tmp_dir, 'redfish', 'boot.iso')
            self.assertEqual('http://localhost/redfish/boot.iso', url)
            with open(published) as published_file:
                self.assertEqual('image', published_file.read())

    @mock.patch.object(utils, 'execute', autospec=True)
    @mock.patch.object(shutil, 'copyfile', autospec=True)
    @mock.patch.object(os, 'link', autospec=True)
    @mock.patch.object(os, 'chmod', autospec=True)
    @mock.patch.object(os.path, 'samefile', autospec=True)
    def test_publish_local_already_published(
            self, mock_samefile, mock_chmod, mock_link, mock_copyfile,
            mock_execute):
        mock_samefile.return_value = True
        with tempfile.TemporaryDirectory() as tmp_dir:
            self.config(http_root=tmp_dir, group='deploy')
            public_dir = os.path.join(tmp_dir, 'redfish')
            os.mkdir(public_dir)
            published = os.path.join(public_dir, 'boot.iso')
            with open(published, 'w') as published_file:
                published_file.write('image')

            url = self.publisher.publish('file.iso', 'boot.iso')

            self.assertEqual('http://localhost/redfish/boot.iso', url)
            mock_chmod.assert_called_once_with(published, 0o644)
            mock_link.assert_not_called()
            mock_copyfile.assert_not_called()
            mock_execute.assert_not_called()

    @mock.patch.object(utils, 'unlink_without_raise', autospec=True)
    def test_unpublish_local(self, mock_unlink):
        object_name = 'boot.iso'
        expected_file = '/httpboot/redfish/' + object_name

        self.publisher.unpublish(object_name)

        mock_unlink.assert_called_once_with(expected_file)


class NFSPublisherTestCase(db_base.DbTestCase):

    def setUp(self):
        super().setUp()
        self.config(base_url='nfs://server/export', group='nfs')
        self.config(share_path='/mnt/nfs/ironic', group='nfs')

    @mock.patch.object(shutil, 'copy2', autospec=True)
    @mock.patch.object(os, 'makedirs', autospec=True)
    def test_publish(self, mock_makedirs, mock_copy2):
        publisher = image_publisher.NFSPublisher()
        url = publisher.publish('/tmp/file.iso', 'boot.iso')
        self.assertEqual(
            'nfs://server/export/mnt/nfs/ironic/boot.iso', url)
        mock_makedirs.assert_called_once_with(
            '/mnt/nfs/ironic', exist_ok=True)
        mock_copy2.assert_called_once_with(
            '/tmp/file.iso', '/mnt/nfs/ironic/boot.iso')

    def test_publish_missing_base_url(self):
        self.config(base_url=None, group='nfs')
        publisher = image_publisher.NFSPublisher()
        self.assertRaises(
            exception.InvalidParameterValue,
            publisher.publish, '/tmp/file.iso', 'boot.iso')

    def test_publish_missing_share_path(self):
        self.config(share_path=None, group='nfs')
        publisher = image_publisher.NFSPublisher()
        self.assertRaises(
            exception.InvalidParameterValue,
            publisher.publish, '/tmp/file.iso', 'boot.iso')

    @mock.patch.object(utils, 'unlink_without_raise', autospec=True)
    def test_unpublish(self, mock_unlink):
        publisher = image_publisher.NFSPublisher()
        publisher.unpublish('boot.iso')
        mock_unlink.assert_called_once_with(
            '/mnt/nfs/ironic/boot.iso')


class CIFSPublisherTestCase(db_base.DbTestCase):

    def setUp(self):
        super().setUp()
        self.config(base_url='cifs://server/share', group='cifs')
        self.config(share_path='/mnt/cifs/ironic', group='cifs')
        self.config(username='user', group='cifs')
        self.config(password='pass', group='cifs')

    @mock.patch.object(shutil, 'copy2', autospec=True)
    @mock.patch.object(os, 'makedirs', autospec=True)
    def test_publish(self, mock_makedirs, mock_copy2):
        publisher = image_publisher.CIFSPublisher()
        url = publisher.publish('/tmp/file.iso', 'boot.iso')
        self.assertEqual(
            'cifs://server/share/mnt/cifs/ironic/boot.iso', url)
        mock_makedirs.assert_called_once_with(
            '/mnt/cifs/ironic', exist_ok=True)
        mock_copy2.assert_called_once_with(
            '/tmp/file.iso', '/mnt/cifs/ironic/boot.iso')

    def test_publish_missing_base_url(self):
        self.config(base_url=None, group='cifs')
        publisher = image_publisher.CIFSPublisher()
        self.assertRaises(
            exception.InvalidParameterValue,
            publisher.publish, '/tmp/file.iso', 'boot.iso')

    def test_publish_missing_share_path(self):
        self.config(share_path=None, group='cifs')
        publisher = image_publisher.CIFSPublisher()
        self.assertRaises(
            exception.InvalidParameterValue,
            publisher.publish, '/tmp/file.iso', 'boot.iso')

    @mock.patch.object(utils, 'unlink_without_raise', autospec=True)
    def test_unpublish(self, mock_unlink):
        publisher = image_publisher.CIFSPublisher()
        publisher.unpublish('boot.iso')
        mock_unlink.assert_called_once_with(
            '/mnt/cifs/ironic/boot.iso')

    def test_get_credentials(self):
        publisher = image_publisher.CIFSPublisher()
        username, password = publisher.get_credentials()
        self.assertEqual('user', username)
        self.assertEqual('pass', password)

    def test_get_credentials_none(self):
        self.config(username=None, group='cifs')
        self.config(password=None, group='cifs')
        publisher = image_publisher.CIFSPublisher()
        username, password = publisher.get_credentials()
        self.assertIsNone(username)
        self.assertIsNone(password)
