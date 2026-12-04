"""Run: python -m unittest discover -s tests -p test_soPDF.py -v"""
import copy
from datetime import datetime
import json
import logging
import os
from pathlib import Path
import socket
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
import pypdfium2 as pdfium

import soPDF as split


def make_pdf(path, count=4):
    with pdfium.PdfDocument.new() as document:
        for _ in range(count):
            page = document.new_page(595.28, 841.89)
            page.close()
        document.save(path)


class SplitTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        clock = patch.object(split, 'datetime', wraps=datetime)
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.clock.now.return_value = datetime(2026, 11, 10, 10, 0)
        self.cfg = copy.deepcopy(split.DEFAULTS)
        self.cfg['blankPages']['enabled'] = False  # PDF vuoti legacy con lettore simulato.
        self.cfg['out_pdf_dir_separation'] = True
        self.cfg['paths'] = {key: str(self.root / key) for key in self.cfg['paths']}
        self.cfg['minFileAgeSec'] = 0
        self.cfg['compression']['enabled'] = False
        self.logger = logging.getLogger(f'split-test-{id(self)}')
        self.logger.addHandler(logging.NullHandler())
        self.runner = split.Runner(self.cfg, self.logger)
        for folder in self.runner.paths.values():
            folder.mkdir()

    def reader(self, command, **kwargs):
        result = Path(command[command.index('-outputTemplatePath') + 1])
        result.write_text(json.dumps({'barcode_top': 'S0000854'}), encoding='utf-8')
        self.assertNotIn('shell', kwargs)
        return subprocess.CompletedProcess(command, 0, 'OK', '')

    def input(self, name='a.pdf', count=4):
        source = self.runner.paths['in_pdf'] / name
        make_pdf(source, count)
        return source

    def test_blank_config_validation(self):
        path = self.root / 'blank-config.jsonc'
        for settings in ({'enabled': 'true'}, {'dpi': 0}, {'dpi': 601},
                         {'maxContentPercent': -1}, {'maxContentPercent': 101},
                         {'whiteThreshold': 256}, {'colorThreshold': 0},
                         {'whiteThreshold': 245.5}):
            with self.subTest(settings=settings):
                path.write_text(json.dumps({'blankPages': settings}), encoding='utf-8')
                with self.assertRaises(split.ConfigError):
                    split.load_config(path)
        cfg = split.load_config(split.ROOT / 'soPDF_config.jsonc')
        self.assertTrue(cfg['blankPages']['enabled'])
        self.assertEqual(split.DEFAULTS['blankPages']['maxContentPercent'], 0.1)
        self.assertEqual(split.DEFAULTS['paths']['blank_pdf'], 'pagine_bianche')

    def test_blank_analysis_real_pdf_colors_noise_and_threshold(self):
        from PIL import ImageDraw
        cfg = copy.deepcopy(self.cfg['blankPages'])
        cfg['dpi'] = 100
        source = self.root / 'image.pdf'
        for label, color, box, expected in (
                ('white', 'white', None, True),
                ('light gray', (250, 250, 250), None, True),
                ('black', 'black', None, False),
                ('gray', (200, 200, 200), None, False),
                ('red', 'red', None, False),
                ('pale yellow', (255, 255, 220), None, False),
                ('noise', 'white', (10, 10, 11, 11), True),
                ('small barcode', 'white', (500, 10, 599, 29), False)):
            with self.subTest(label=label):
                with Image.new('RGB', (600, 800), color) as image:
                    if box:
                        ImageDraw.Draw(image).rectangle(box, fill='black')
                    image.save(source, 'PDF', resolution=100, quality=100, subsampling=0)
                result = split.blank_page_analysis(source, cfg)
                self.assertEqual(result['isBlank'], expected, result)
        cfg['maxContentPercent'] = 1
        self.assertTrue(split.blank_page_analysis(source, cfg)['isBlank'])
        cfg['maxContentPercent'] = 0
        self.assertFalse(split.blank_page_analysis(source, cfg)['isBlank'])

    def test_blank_pages_saved_counted_without_reader(self):
        self.cfg['blankPages']['enabled'] = True
        source = self.input(count=2)
        original = source.read_bytes()
        with patch.object(split.subprocess, 'run') as reader, \
                patch.object(split, 'rotate_page_180') as rotate, \
                patch.object(split, 'compress_page') as compress:
            self.assertEqual(self.runner.run(), 0)
        reader.assert_not_called()
        rotate.assert_not_called()
        compress.assert_not_called()
        self.assertEqual(len(list(self.runner.paths['blank_pdf'].glob('*/*.pdf'))), 2)
        self.assertFalse(list(self.runner.paths['out_pdf'].rglob('*.pdf')))
        self.assertFalse(list(self.runner.paths['err_pdf'].rglob('*.pdf')))
        self.assertEqual(next(self.runner.paths['worked_pdf'].glob('*/*.pdf')).read_bytes(), original)
        self.assertEqual(self.runner.totals['blank'], 2)
        report = json.loads(self.runner.report.path.read_text(encoding='utf-8'))
        self.assertEqual(report['totals']['blank'], 2)
        self.assertEqual(report['pdfs'][0]['blank'], 2)
        self.assertEqual(report['pdfs'][0]['processedPages'], 2)
        self.assertEqual(report['totals']['ko'], 0)
        self.assertEqual(report['totals']['ok'], 0)
        email, _ = split.reporting.render_email([report], self.runner.report.template)
        self.assertIn('Pagine bianche: 2', email['textContent'])
        self.assertIn('Bianche: 2', email['textContent'])
        self.assertIn('PAGINE BIANCHE', email['htmlContent'])
        self.assertIn('Bianche: 2', email['htmlContent'])

    def test_blank_mixed_pages_and_parallel_counts(self):
        self.cfg['blankPages']['enabled'] = True
        self.cfg['parallel']['maxWorkers'] = 2
        self.input(count=4)

        def analyze(source, cfg):
            blank = int(source.stem) % 2 == 0
            return {'isBlank': blank, 'contentPercent': 0 if blank else 1}

        with patch.object(split, 'blank_page_analysis', side_effect=analyze), \
                patch.object(split.subprocess, 'run', side_effect=self.reader) as reader:
            self.assertEqual(self.runner.run(), 0)
        self.assertEqual(reader.call_count, 2)
        report = self.runner.report.data
        self.assertEqual(report['totals']['blank'], 2)
        self.assertEqual(report['totals']['ok'], 2)
        self.assertEqual(report['totals']['total_pages'], 4)

    def test_blank_analysis_failure_keeps_barcode_path(self):
        self.cfg['blankPages']['enabled'] = True
        self.input(count=1)
        with patch.object(split, 'blank_page_analysis', side_effect=RuntimeError('render')), \
                patch.object(split.subprocess, 'run', side_effect=self.reader) as reader:
            self.assertEqual(self.runner.run(), 0)
        reader.assert_called_once()
        self.assertEqual(self.runner.totals['blank'], 0)
        self.assertEqual(self.runner.totals['ok'], 1)

    def test_blank_disabled_does_not_analyze(self):
        self.input(count=1)
        with patch.object(split, 'blank_page_analysis') as analysis, \
                patch.object(split.subprocess, 'run', side_effect=self.reader):
            self.assertEqual(self.runner.run(), 0)
        analysis.assert_not_called()

    def test_blank_completed_output_checked_on_resume(self):
        self.cfg['blankPages']['enabled'] = True
        job = self.runner.create_job(self.input(count=1))
        job.state['count'] = split.split_pages(job.folder / job.state['origin'], job.folder / 'pages')
        job.state['phase'] = 'pages'
        job.save()
        self.runner.process_page(job, 1)
        Path(job.state['pages']['1']['destination']).unlink()
        with self.assertRaisesRegex(OSError, 'Output completato assente'):
            self.runner.process_job(job)

    def test_blank_publish_resume_without_reanalysis(self):
        self.cfg['blankPages']['enabled'] = True
        self.cfg['keepTemp'] = True
        self.input(count=1)
        publish = split.Job.publish

        def interrupted(job, source, directory, stem, record, logger, **kwargs):
            result = publish(job, source, directory, stem, record, logger, **kwargs)
            if record.get('kind') == 'blank':
                record['status'] = 'publishing'
                job.save()
                raise OSError('interrupted after publication')
            return result

        with patch.object(split.Job, 'publish', new=interrupted):
            self.assertEqual(self.runner.run(), 1)
        with patch.object(split, 'blank_page_analysis') as analysis, \
                patch.object(split.subprocess, 'run') as reader:
            self.assertEqual(self.runner.run(), 0)
        analysis.assert_not_called()
        reader.assert_not_called()
        self.assertEqual(len(list(self.runner.paths['blank_pdf'].glob('*/*.pdf'))), 1)
        self.assertEqual(self.runner.report.data['totals']['blank'], 1)

    def continuation_job(self, count):
        self.cfg['barcode']['appendWithoutBarcode'] = True
        self.cfg['barcode']['validationRegex'] = '^[sS][0-9]{7}$'
        self.cfg['onDuplicate'] = 'append'
        self.cfg['keepTemp'] = True
        return self.flat_job(count)

    def continuation_reader(self, values):
        def reader(command, **kwargs):
            number = int(Path(command[-1]).name.split('.')[0])
            value = values.get(number, 'N/A')
            result = Path(command[command.index('-outputTemplatePath') + 1])
            result.write_text(json.dumps({'barcode_top': value}), encoding='utf-8')
            return subprocess.CompletedProcess(command, int(value == 'N/A'), '', '')
        return reader

    def assert_pdf_widths(self, name, expected):
        with pdfium.PdfDocument(self.runner.paths['out_pdf'] / name) as document:
            widths = []
            rotations = []
            for index in range(len(document)):
                page = document[index]
                widths.append(round(page.get_width()))
                rotations.append(page.get_rotation())
                page.close()
        self.assertEqual(widths, expected)
        self.assertEqual(rotations, [0] * len(expected))

    def test_continuation_requested_sequence_blanks_and_new_barcodes(self):
        job = self.continuation_job(10)
        self.cfg['blankPages']['enabled'] = True
        self.cfg['parallel']['maxWorkers'] = 8

        def analyze(source, cfg):
            blank = int(source.stem) in (2, 9, 10)
            return {'isBlank': blank, 'contentPercent': 0 if blank else 5}

        with patch.object(split, 'blank_page_analysis', side_effect=analyze), \
                patch.object(split.subprocess, 'run', side_effect=self.continuation_reader(
                    {1: 'S0002440', 4: 'S0002441', 5: 'S0002450', 6: 'S0002460'})), \
                patch.object(split, 'ThreadPoolExecutor') as pool:
            self.assertEqual(self.runner.run(), 0)
        pool.assert_not_called()
        self.assert_pdf_widths('S0002440.pdf', [301, 303])
        self.assert_pdf_widths('S0002441.pdf', [304])
        self.assert_pdf_widths('S0002450.pdf', [305])
        self.assert_pdf_widths('S0002460.pdf', [306, 307, 308])
        state = json.loads((job.folder / 'job.json').read_text())
        self.assertEqual(state['pages']['8']['barcodePage'], 6)
        self.assertTrue(state['pages']['8']['continuation'])
        self.assertEqual(self.runner.report.data['totals']['ok'], 7)
        self.assertEqual(self.runner.report.data['totals']['blank'], 3)
        self.assertEqual(self.runner.report.data['totals']['ko'], 0)

    def test_continuation_across_sources_requires_new_barcode(self):
        job = self.continuation_job(4)
        with patch.object(split.subprocess, 'run', side_effect=self.continuation_reader({1: 'S0002441'})):
            self.runner.process_job(job)
        # Il nuovo sorgente non eredita il seriale, neppure se l'output esiste.
        source = self.input('b.pdf', count=5)
        job = self.runner.create_job(source)
        job.state.update(phase='pages', count=split.split_pages(job.folder / source.name, job.folder / 'pages'))
        for number in range(1, 6):
            with pdfium.PdfDocument.new() as document:
                page = document.new_page(400 + number, 500)
                page.close()
                document.save(job.folder / 'pages' / f'{number}.pdf')
        job.save()
        with patch.object(split.subprocess, 'run', side_effect=self.continuation_reader(
                {2: 'S0002441', 5: 'S0002450'})):
            self.runner.process_job(job)
        self.assertEqual(job.state['pages']['1']['kind'], 'ko')
        self.assert_pdf_widths('S0002441.pdf', [301, 302, 303, 304, 402, 403, 404])
        self.assert_pdf_widths('S0002450.pdf', [405])

    def test_continuation_regex_mismatch_and_disabled_rotation(self):
        job = self.continuation_job(3)
        self.cfg['barcode']['rotationOnFailureReading'] = False
        with patch.object(split.subprocess, 'run', side_effect=self.continuation_reader(
                {1: 'S0002441', 2: 'OTHER'})) as reader:
            self.runner.process_job(job)
        self.assertEqual(reader.call_count, 3)
        self.assert_pdf_widths('S0002441.pdf', [301, 302, 303])
        self.assertIn('regex', job.state['pages']['2']['continuationReason'])

    def test_continuation_technical_errors_remain_ko(self):
        job = self.continuation_job(6)
        good_reader = self.continuation_reader({1: 'S0002441'})

        def reader(command, **kwargs):
            number = int(Path(command[-1]).name.split('.')[0])
            result = Path(command[command.index('-outputTemplatePath') + 1])
            if number == 2:
                raise subprocess.TimeoutExpired(command, 1)
            if number == 3:
                result.write_text('{', encoding='utf-8')
            elif number == 4:
                return subprocess.CompletedProcess(command, 2, '', 'reader failed')
            elif number == 5:
                return subprocess.CompletedProcess(command, 0, '', '')
            else:
                return good_reader(command, **kwargs)
            return subprocess.CompletedProcess(command, 0, '', '')

        with patch.object(split.subprocess, 'run', side_effect=reader):
            self.runner.process_job(job)
        for number in (2, 3, 4, 5):
            self.assertEqual(job.state['pages'][str(number)]['kind'], 'ko')
        self.assert_pdf_widths('S0002441.pdf', [301, 306])

    def test_continuation_blank_analysis_failure_does_not_append(self):
        job = self.continuation_job(2)
        self.cfg['blankPages']['enabled'] = True
        with patch.object(split, 'blank_page_analysis', side_effect=RuntimeError('render failed')), \
                patch.object(split.subprocess, 'run', side_effect=self.continuation_reader({1: 'S0002441'})):
            self.runner.process_job(job)
        self.assertEqual(job.state['pages']['2']['kind'], 'ko')
        self.assert_pdf_widths('S0002441.pdf', [301])

    def test_continuation_resume_after_publication_does_not_duplicate(self):
        job = self.continuation_job(4)
        publish = split.Job.publish

        def interrupted(job, source, directory, stem, record, logger, **kwargs):
            target = publish(job, source, directory, stem, record, logger, **kwargs)
            if record.get('continuation'):
                record['status'] = 'publishing'
                job.save()
                raise OSError('interrupted')
            return target

        with patch.object(split.subprocess, 'run', side_effect=self.continuation_reader({1: 'S0002441'})), \
                patch.object(split.Job, 'publish', new=interrupted):
            self.assertEqual(self.runner.run(), 1)
        # La modalità appartiene al job, non al config modificato dopo l'arresto.
        self.cfg['barcode']['appendWithoutBarcode'] = False
        with patch.object(split.subprocess, 'run', side_effect=self.continuation_reader({})) as reader:
            self.assertEqual(self.runner.run(), 0)
        self.assertEqual(reader.call_count, 4)  # Solo pagine 3 e 4, ciascuna con retry.
        self.assert_pdf_widths('S0002441.pdf', [301, 302, 303, 304])

    def test_continuation_config_requires_append_and_boolean(self):
        path = self.root / 'config.jsonc'
        for cfg in ({'barcode': {'appendWithoutBarcode': True}},
                    {'barcode': {'appendWithoutBarcode': 'true'}, 'onDuplicate': 'append'}):
            path.write_text(json.dumps(cfg), encoding='utf-8')
            with self.assertRaises(split.ConfigError):
                split.load_config(path)
        cfg = split.load_config(split.ROOT / 'soPDF_config.jsonc')
        self.assertTrue(cfg['barcode']['appendWithoutBarcode'])
        self.assertFalse(split.DEFAULTS['barcode']['appendWithoutBarcode'])

    def test_continuation_legacy_job_does_not_inherit_new_config(self):
        job = self.continuation_job(2)
        del job.state['appendWithoutBarcode']
        job.save()
        with patch.object(split.subprocess, 'run', side_effect=self.continuation_reader({1: 'S0002441'})):
            self.runner.process_job(job)
        self.assertEqual(job.state['pages']['2']['kind'], 'ko')
        self.assert_pdf_widths('S0002441.pdf', [301])

    def test_continuation_one_technical_retry_prevents_append(self):
        job = self.continuation_job(2)
        with patch.object(split, 'extract_barcode', side_effect=[
                'S0002441', split.PageError('timeout'),
                split.PageError('N/A', continuation=True)]):
            self.runner.process_job(job)
        self.assertEqual(job.state['pages']['2']['kind'], 'ko')
        self.assert_pdf_widths('S0002441.pdf', [301])

    def test_continuation_resume_before_replace_restores_association(self):
        job = self.continuation_job(3)
        replace = split.os.replace

        def interrupted(source, target):
            if Path(target).name == 'S0002441.pdf' and Path(target).exists():
                raise OSError('interrupted before replace')
            return replace(source, target)

        with patch.object(split.subprocess, 'run', side_effect=self.continuation_reader({1: 'S0002441'})), \
                patch.object(split.os, 'replace', side_effect=interrupted):
            self.assertEqual(self.runner.run(), 1)
        self.assert_pdf_widths('S0002441.pdf', [301])
        with patch.object(split.subprocess, 'run', side_effect=self.continuation_reader({})) as reader:
            self.assertEqual(self.runner.run(), 0)
        self.assertEqual(reader.call_count, 2)
        self.assert_pdf_widths('S0002441.pdf', [301, 302, 303])

    def test_jsonc_strings_comments_and_trailing_commas(self):
        text = r'''{
          "url": "https://host/a/*keep*/", // comment
          "path": "\\\\nas\\share", /* comment */
          "quoted": "say \"//hello\"",
          "list": [1, 2,],
        }'''
        data = split.parse_jsonc(text)
        self.assertEqual(data['url'], 'https://host/a/*keep*/')
        self.assertEqual(data['quoted'], 'say "//hello"')
        self.assertEqual(data['list'], [1, 2])
        with self.assertRaises(json.JSONDecodeError) as caught:
            split.parse_jsonc('{\n "a": /* missing')
        self.assertEqual(caught.exception.lineno, 2)
        with self.assertRaises(json.JSONDecodeError):
            split.parse_jsonc('{\n "a": }')

    def test_config_defaults_and_types(self):
        path = self.root / 'config.jsonc'
        for value in ({}, {'parallel': {'maxWorkers': None}}, {'parallel': {'maxWorkers': 0}}):
            path.write_text(json.dumps(value), encoding='utf-8')
            self.assertEqual(split.load_config(path)['parallel']['maxWorkers'], 1)
            self.assertTrue(split.load_config(path)['barcode']['rotationOnFailureReading'])
        path.write_text(json.dumps({'barcode': {'rotationOnFailureReading': False}}), encoding='utf-8')
        self.assertFalse(split.load_config(path)['barcode']['rotationOnFailureReading'])
        for value in ({'extractor': {'timeoutSec': 'abc'}}, {'parallel': {'maxWorkers': True}},
                      {'log': {'maxSizeMB': -1}}, {'unknown': 1},
                      {'barcode': {'rotationOnFailureReading': 'true'}},
                      {'barcode': {'rotationOnFailureReading': 1}},
                      {'barcode': {'validationRegex': '['}}, {'paths': {'in_pdf': '.'}}):
            path.write_text(json.dumps(value), encoding='utf-8')
            with self.subTest(value=value), self.assertRaises(split.ConfigError):
                split.load_config(path)
        self.assertEqual(split.load_config(split.ROOT / 'soPDF_config.jsonc')['log']['maxSizeMB'], 10)

    def test_atomic_json_retries_transient_permission_error(self):
        path = self.root / 'state.json'
        split.atomic_json(path, {'old': True})
        replace = split.os.replace

        def flaky_replace(src, dst):
            if mocked.call_count < 3:
                raise PermissionError('locked')
            return replace(src, dst)

        with patch.object(split.os, 'replace', side_effect=flaky_replace) as mocked, \
                patch.object(split.time, 'sleep') as sleep:
            split.atomic_json(path, {'new': True})
        self.assertEqual(mocked.call_count, 3)
        self.assertEqual(sleep.call_count, 2)
        self.assertEqual(json.loads(path.read_text()), {'new': True})
        self.assertFalse(path.with_suffix('.pending').exists())

    def test_atomic_json_persistent_permission_error_preserves_old_state(self):
        path = self.root / 'state.json'
        split.atomic_json(path, {'old': True})
        with patch.object(split.os, 'replace', side_effect=PermissionError('locked')) as replace, \
                patch.object(split.time, 'sleep') as sleep:
            with self.assertRaises(PermissionError):
                split.atomic_json(path, {'new': True})
        self.assertEqual(replace.call_count, 10)
        self.assertEqual(sleep.call_count, 9)
        self.assertEqual(json.loads(path.read_text()), {'old': True})

    def test_split_dimensions(self):
        source = self.input()
        folder = self.root / 'pages'
        self.assertEqual(split.split_pages(source, folder), 4)
        for number in range(1, 5):
            with pdfium.PdfDocument(folder / f'{number}.pdf') as doc:
                self.assertEqual(len(doc), 1)
                page = doc[0]
                self.assertAlmostEqual(page.get_width(), 595.28, places=1)
                page.close()

    def test_four_pages_and_duplicates(self):
        self.input()
        with patch.object(split.subprocess, 'run', side_effect=self.reader) as reader:
            self.assertEqual(self.runner.run(), 0)
            self.assertEqual(reader.call_count, 4)
        self.assertEqual(sorted(p.name for p in self.runner.paths['out_pdf'].glob('*/*.pdf')),
                         ['S0000854.pdf', 'S0000854_1.pdf', 'S0000854_2.pdf', 'S0000854_3.pdf'])
        self.assertEqual(len(list(self.runner.paths['worked_pdf'].glob('*/*.pdf'))), 1)
        self.assertEqual(list(self.runner.paths['in_pdf'].iterdir()), [])
        self.assertEqual(list(self.runner.paths['tempDir'].iterdir()), [])

    def test_readonly_source_cleanup(self):
        source = self.input(count=1)
        source.chmod(stat.S_IRUSR)
        with patch.object(split.subprocess, 'run', side_effect=self.reader):
            self.assertEqual(self.runner.run(), 0)
        self.assertEqual(list(self.runner.paths['tempDir'].iterdir()), [])
        self.assertEqual(len(list(self.runner.paths['worked_pdf'].glob('*/261110_a.pdf'))), 1)

    def test_cleanup_failure_keeps_done_state_and_resumes(self):
        source = self.input(count=1)
        with patch.object(split.subprocess, 'run', side_effect=self.reader), \
                patch.object(split.shutil, 'rmtree', side_effect=PermissionError('locked pages')):
            self.assertEqual(self.runner.run(), 0)
        folder = next(self.runner.paths['tempDir'].iterdir())
        self.assertEqual(json.loads((folder / 'job.json').read_text())['phase'], 'done')
        self.assertFalse((folder / source.name).exists())
        with patch.object(split.subprocess, 'run') as reader:
            self.assertEqual(self.runner.run(), 0)
            reader.assert_not_called()
        self.assertFalse(folder.exists())

    def test_cleanup_final_rmdir_failure_restores_state(self):
        source = self.input(count=1)
        job = self.runner.create_job(source)
        job.state['phase'] = 'done'
        job.save()
        with patch.object(Path, 'rmdir', side_effect=PermissionError('locked folder')):
            self.assertFalse(split.cleanup_job(job, self.logger))
        self.assertEqual(json.loads((job.folder / 'job.json').read_text())['phase'], 'done')
        self.assertTrue(split.cleanup_job(job, self.logger))

    def test_orphan_folder_warns_without_failing_or_deleting(self):
        folder = self.runner.paths['tempDir'] / 'orphan'
        folder.mkdir()
        (folder / 'source.pdf').write_bytes(b'keep')
        with self.assertLogs(self.logger, logging.WARNING) as captured:
            self.assertEqual(self.runner.run(), 0)
        self.assertIn('cartella orfana', captured.output[0])
        self.assertEqual((folder / 'source.pdf').read_bytes(), b'keep')

    def test_homonyms_separate_jobs_and_failed_pages(self):
        def fail_third(command, **kwargs):
            if Path(command[-1]).name.split('.')[0] == '3':
                return subprocess.CompletedProcess(command, 1, 'barcode N/A', 'bad barcode')
            return self.reader(command, **kwargs)
        for _ in range(2):
            self.input('a.PDF')
            with patch.object(split.subprocess, 'run', side_effect=fail_third):
                self.assertEqual(self.runner.run(), 1)
        failed = list(self.runner.paths['err_pdf'].glob('*/*_p3.pdf'))
        self.assertEqual(len(failed), 2)
        self.assertNotEqual(failed[0].parent, failed[1].parent)
        self.assertEqual(len(list(self.runner.paths['worked_pdf'].glob('*/*.pdf'))), 2)

    def test_multiple_sources_and_threads(self):
        self.cfg['parallel']['maxWorkers'] = 3
        self.input('a.pdf', 3)
        self.input('b.PDF', 3)
        with patch.object(split.subprocess, 'run', side_effect=self.reader):
            self.assertEqual(self.runner.run(), 0)
        self.assertEqual(len(list(self.runner.paths['out_pdf'].glob('*/*.pdf'))), 6)
        self.assertEqual(self.runner.totals['jobs'], 2)

    def test_page_errors(self):
        source = self.input(count=1)
        result = self.root / 'result.json'
        scenarios = ['missing', 'corrupt', 'na', 'regex', 'exit', 'timeout']
        for case in scenarios:
            def reader(command, **kwargs):
                if case == 'timeout':
                    raise subprocess.TimeoutExpired(command, 1, output=b'partial')
                if case == 'corrupt':
                    result.write_text('{', encoding='utf-8')
                elif case not in ('missing', 'exit'):
                    result.write_text(json.dumps({'barcode_top': 'N/A' if case == 'na' else 'ABC'}), encoding='utf-8')
                return subprocess.CompletedProcess(command, int(case == 'exit'), 'detail', 'failure')
            cfg = copy.deepcopy(self.cfg)
            cfg['barcode']['validationRegex'] = r'S\d+'
            with self.subTest(case=case), patch.object(split.subprocess, 'run', side_effect=reader):
                with self.assertRaises(split.PageError):
                    split.extract_barcode(source, result, cfg, self.logger, 'test')

    def test_optional_validation_regex_config(self):
        path = self.root / 'config.jsonc'
        for barcode in ({}, {'validationRegex': ''}, {'validationRegex': '   '}):
            with self.subTest(barcode=barcode):
                path.write_text(json.dumps({'barcode': barcode}), encoding='utf-8')
                self.assertFalse(split.load_config(path)['barcode']['validationRegex'].strip())
        supplied = split.load_config(split.ROOT / 'soPDF_config.jsonc')
        self.assertEqual(supplied['barcode']['validationRegex'], '^[sS][0-9]{7}$')

    def test_validation_regex_values_and_case(self):
        source = self.input(count=1)
        result = self.root / 'result.json'
        cases = [
            ('^[sS][0-9]{7}$', 'S0000957', True),
            ('^[sS][0-9]{7}$', 's0001087', True),
            ('^S[0-9]{7}$', 's0001087', False),
            ('^s[0-9]{7}$', 'S0000957', False),
            ('^s[0-9]{7}$', 's0001087', True),
        ]
        cases.extend(('^[sS][0-9]{7}$', value, False)
                     for value in ('X123', 'S123', 'S00009570', 'S000095A', 'S００００９５７'))
        cases.extend((pattern, value, True) for pattern in ('', '   ', None)
                     for value in ('X123', 'abc', 'S0000957', 'abc\ndef'))
        cases.extend((pattern, value, False) for pattern in ('', '   ', None)
                     for value in ('N/A', '', None, 123))
        for pattern, value, accepted in cases:
            with self.subTest(pattern=pattern, value=value):
                cfg = copy.deepcopy(self.cfg)
                if pattern is None:
                    del cfg['barcode']['validationRegex']
                else:
                    cfg['barcode']['validationRegex'] = pattern

                def reader(command, **kwargs):
                    result.write_text(json.dumps({'barcode_top': value}), encoding='utf-8')
                    return subprocess.CompletedProcess(command, 0, '', '')

                with patch.object(split.subprocess, 'run', side_effect=reader):
                    if accepted:
                        self.assertEqual(split.extract_barcode(source, result, cfg, self.logger, 'test'),
                                         split.safe_stem(value))
                    else:
                        with self.assertRaises(split.PageError):
                            split.extract_barcode(source, result, cfg, self.logger, 'test')

    def test_regex_failure_retries_then_ko(self):
        self.cfg['barcode']['validationRegex'] = '^[sS][0-9]{7}$'
        for number, value in enumerate(('X123', 'S123', 'S00009570', 'S000095A')):
            self.input(f'bad{number}.pdf', count=1)

            def reader(command, **kwargs):
                result = Path(command[command.index('-outputTemplatePath') + 1])
                result.write_text(json.dumps({'barcode_top': value}), encoding='utf-8')
                return subprocess.CompletedProcess(command, 0, '', '')

            with self.subTest(value=value), patch.object(split.subprocess, 'run', side_effect=reader) as mock:
                self.assertEqual(self.runner.run(), 1)
                self.assertEqual(mock.call_count, 2)
                self.assertEqual(Path(mock.call_args_list[1].args[0][-1]).name, '1.rot180.pdf')
        self.assertEqual(len(list(self.runner.paths['err_pdf'].glob('*/*.pdf'))), 4)
        self.assertEqual(list(self.runner.paths['out_pdf'].glob('*/*.pdf')), [])

    def test_regex_valid_values_keep_filename_case(self):
        self.cfg['barcode']['validationRegex'] = '^[sS][0-9]{7}$'
        for number, value in enumerate(('S0000957', 's0001087')):
            self.input(f'valid{number}.pdf', count=1)

            def reader(command, **kwargs):
                result = Path(command[command.index('-outputTemplatePath') + 1])
                result.write_text(json.dumps({'barcode_top': value}), encoding='utf-8')
                return subprocess.CompletedProcess(command, 0, '', '')

            with patch.object(split.subprocess, 'run', side_effect=reader) as mock:
                self.assertEqual(self.runner.run(), 0)
                self.assertEqual(mock.call_count, 1)
        self.assertEqual(sorted(p.name for p in self.runner.paths['out_pdf'].glob('*/*.pdf')),
                         ['S0000957.pdf', 's0001087.pdf'])

    def test_na_still_retries_without_regex(self):
        self.input(count=1)

        def reader(command, **kwargs):
            result = Path(command[command.index('-outputTemplatePath') + 1])
            result.write_text(json.dumps({'barcode_top': 'N/A'}), encoding='utf-8')
            return subprocess.CompletedProcess(command, 0, '', '')

        with patch.object(split.subprocess, 'run', side_effect=reader) as mock:
            self.assertEqual(self.runner.run(), 1)
            self.assertEqual(mock.call_count, 2)

    def test_rotation_disabled_does_not_retry(self):
        self.cfg['barcode']['rotationOnFailureReading'] = False
        self.input(count=1)
        with patch.object(split, 'extract_barcode', side_effect=split.PageError('empty')) as reader, \
                patch.object(split, 'rotate_page_180') as rotate:
            self.assertEqual(self.runner.run(), 1)
        self.assertEqual(reader.call_count, 1)
        rotate.assert_not_called()
        self.assertEqual(len(list(self.runner.paths['err_pdf'].glob('*/*.pdf'))), 1)

    def test_first_read_success_does_not_rotate(self):
        self.input(count=1)
        with patch.object(split.subprocess, 'run', side_effect=self.reader) as reader, \
                patch.object(split, 'rotate_page_180') as rotate:
            self.assertEqual(self.runner.run(), 0)
        self.assertEqual(reader.call_count, 1)
        rotate.assert_not_called()

    def test_rotated_success_is_saved_and_compressed_from_rotated_page(self):
        self.input(count=1)
        self.cfg['keepTemp'] = True
        with patch.object(split, 'extract_barcode', side_effect=[split.PageError('empty'), 'CODE']) as reader, \
                patch.object(split, 'compress_page', side_effect=lambda source, *args: source) as compress:
            self.assertEqual(self.runner.run(), 0)
        first, second = reader.call_args_list
        self.assertEqual(first.args[0].name, '1.pdf')
        self.assertEqual(second.args[0].name, '1.rot180.pdf')
        self.assertEqual(second.args[1].name, '1.rot180.json')
        self.assertEqual(compress.call_args.args[0], second.args[0])
        with pdfium.PdfDocument(self.runner.paths['out_pdf'] / '261110_a' / 'CODE.pdf') as document:
            page = document[0]
            self.assertEqual(page.get_rotation(), 180)
            page.close()
        with pdfium.PdfDocument(next(self.runner.paths['worked_pdf'].glob('*/261110_a.pdf'))) as document:
            page = document[0]
            self.assertEqual(page.get_rotation(), 0)
            page.close()
        folder = next(self.runner.paths['tempDir'].iterdir())
        record = json.loads((folder / 'job.json').read_text())['pages']['1']
        self.assertTrue(record['rotated'])
        self.assertEqual(record['savedBytes'], 0)

    def test_two_failures_keep_original_and_both_reasons(self):
        self.input(count=1)
        self.cfg['keepTemp'] = True
        with patch.object(split, 'extract_barcode', side_effect=[split.PageError('first'), split.PageError('second')]) as reader:
            self.assertEqual(self.runner.run(), 1)
        self.assertEqual(reader.call_count, 2)
        destination = next(self.runner.paths['err_pdf'].glob('*/*.pdf'))
        with pdfium.PdfDocument(destination) as document:
            page = document[0]
            self.assertEqual(page.get_rotation(), 0)
            page.close()
        folder = next(self.runner.paths['tempDir'].iterdir())
        record = json.loads((folder / 'job.json').read_text())['pages']['1']
        self.assertIn('first', record['reason'])
        self.assertIn('second', record['reason'])
        self.assertFalse(record['rotated'])
        self.assertEqual(destination.read_bytes(), (folder / 'pages' / '1.pdf').read_bytes())

    def test_timeout_retries_once(self):
        self.input(count=1)
        with patch.object(split.subprocess, 'run', side_effect=[subprocess.TimeoutExpired('reader', 1),
                                                              subprocess.CompletedProcess([], 1, '', '')]) as reader:
            self.assertEqual(self.runner.run(), 1)
        self.assertEqual(reader.call_count, 2)
        self.assertEqual(Path(reader.call_args_list[1].args[0][-1]).name, '1.rot180.pdf')

    def test_rotation_failure_preserves_job_for_resume(self):
        self.input(count=1)
        with patch.object(split, 'extract_barcode', side_effect=split.PageError('empty')), \
                patch.object(split, 'rotate_page_180', side_effect=OSError('disk full')):
            self.assertEqual(self.runner.run(), 1)
        self.assertEqual(len(list(self.runner.paths['tempDir'].glob('*/a.pdf'))), 1)
        self.assertEqual(list(self.runner.paths['err_pdf'].glob('*/*.pdf')), [])
        with patch.object(split.subprocess, 'run', side_effect=self.reader):
            self.assertEqual(self.runner.run(), 0)

    def test_rotated_publish_resume_does_not_read_or_rotate_again(self):
        self.input(count=1)
        with patch.object(split, 'extract_barcode', side_effect=[split.PageError('empty'), 'CODE']), \
                patch.object(split.os, 'link', side_effect=OSError('disk full')):
            self.assertEqual(self.runner.run(), 1)
        with patch.object(split, 'extract_barcode') as reader, patch.object(split, 'rotate_page_180') as rotate:
            self.assertEqual(self.runner.run(), 0)
        reader.assert_not_called()
        rotate.assert_not_called()
        with pdfium.PdfDocument(self.runner.paths['out_pdf'] / '261110_a' / 'CODE.pdf') as document:
            page = document[0]
            self.assertEqual(page.get_rotation(), 180)
            page.close()
        self.assertEqual(len(list(self.runner.paths['out_pdf'].glob('*/*.pdf'))), 1)

    def test_rotate_page_relative_to_existing_rotation(self):
        source = self.root / 'source.pdf'
        target = self.root / 'rotated.pdf'
        for rotation in (0, 90, 180, 270):
            with self.subTest(rotation=rotation):
                with pdfium.PdfDocument.new() as document:
                    page = document.new_page(600, 800)
                    page.set_rotation(rotation)
                    page.close()
                    document.save(source)
                split.rotate_page_180(source, target)
                with pdfium.PdfDocument(target) as document:
                    page = document[0]
                    self.assertEqual(page.get_rotation(), (rotation + 180) % 360)
                    page.close()

    def test_real_barcode_render_respects_rotate(self):
        import pdfplumber
        from barcode_reader import barcode_zone
        from template_engine import render_template_pages
        from test_barcode import fixture
        import template_store

        source = self.runner.paths['in_pdf'] / 'upside_down.pdf'
        # Upright barcode at top right; scan arrives upside down, at bottom left.
        with Image.new('L', (1200, 1600), 255) as upright, fixture() as code:
            upright.paste(code, (450, 40))
            with upright.transpose(Image.Transpose.ROTATE_180) as upside_down:
                upside_down.save(source, 'PDF', resolution=72, quality=95)
        template = {'header': {'fields': {'code': {'type': 'barcode', 'page': 1}}}}
        settings = copy.deepcopy(template_store.DEFAULTS)
        settings['barcode'].update(renderDpi=72, tryRotations=False)

        def render_read(command, **kwargs):
            with pdfplumber.open(command[-1]) as document:
                image = render_template_pages(document, template)[0][0]
                try:
                    value = barcode_zone(image, 450, 40, 720, 160,
                                         config=settings['barcode'])['value']
                finally:
                    image.close()
            result = Path(command[command.index('-outputTemplatePath') + 1])
            result.write_text(json.dumps({'barcode_top': value}), encoding='utf-8')
            return subprocess.CompletedProcess(command, 0, '', '')

        with patch.object(template_store, 'load_config', return_value=settings), \
                patch.object(split.subprocess, 'run', side_effect=render_read) as reader:
            self.assertEqual(self.runner.run(), 0)
        self.assertEqual(reader.call_count, 2)
        self.assertTrue((self.runner.paths['out_pdf'] / '261110_upside_down' / 'ABC123.pdf').is_file())

    def test_corrupt_pdf_archived_in_error(self):
        (self.runner.paths['in_pdf'] / 'bad.pdf').write_bytes(b'not a PDF')
        self.assertEqual(self.runner.run(), 1)
        self.assertEqual(len(list(self.runner.paths['err_pdf'].glob('261110_bad/261110_bad.pdf'))), 1)

    def test_resume_completed_pages_and_publish_intent(self):
        source = self.input(count=2)
        job = self.runner.create_job(source)
        job.state.update(phase='pages', count=split.split_pages(job.folder / source.name, job.folder / 'pages'))
        job.save()
        with patch.object(split.subprocess, 'run', side_effect=self.reader):
            self.runner.process_page(job, 1)
        # Simula morte dopo pubblicazione ma prima del salvataggio esito done.
        record = job.state['pages']['1']
        record['status'] = 'publishing'
        job.save()
        with patch.object(split.subprocess, 'run', side_effect=self.reader) as reader:
            self.assertEqual(self.runner.run(), 0)
            self.assertEqual(reader.call_count, 1)
        self.assertEqual(len(list(self.runner.paths['out_pdf'].glob('*/*.pdf'))), 2)

    def test_disk_failure_keeps_original_for_resume(self):
        self.input(count=1)
        with patch.object(split.subprocess, 'run', side_effect=self.reader), \
                patch.object(split.os, 'link', side_effect=OSError('disk full')):
            self.assertEqual(self.runner.run(), 1)
        self.assertEqual(len(list(self.runner.paths['tempDir'].glob('*/a.pdf'))), 1)
        self.assertEqual(len(list(self.runner.paths['out_pdf'].glob('*/*.pdf'))), 0)
        with patch.object(split.subprocess, 'run') as reader:
            # Intento già pronto: nessuna estrazione ripetuta.
            self.assertEqual(self.runner.run(), 0)
            reader.assert_not_called()

    def test_lock_active_and_stale(self):
        path = self.root / '.lock'
        with split.instance_lock(path, 0, self.logger):
            with self.assertRaises(split.LockError):
                with split.instance_lock(path, 0, self.logger):
                    pass
        self.assertFalse(path.exists())
        path.write_text(json.dumps({'pid': 9999999, 'host': socket.gethostname()}), encoding='utf-8')
        with patch.object(split, 'pid_alive', return_value=False):
            with split.instance_lock(path, 0, self.logger):
                self.assertEqual(json.loads(path.read_text())['pid'], os.getpid())
        self.assertFalse(path.exists())

    def test_incomplete_pickup_not_processed(self):
        source = self.input(count=1)
        job = self.runner.create_job(source)
        job.state['phase'] = 'pickup'
        (job.folder / source.name).write_bytes(b'incomplete copy')
        job.save()
        with patch.object(split.subprocess, 'run') as reader:
            self.assertEqual(self.runner.run(), 1)
            reader.assert_not_called()
        self.assertTrue((job.folder / source.name).exists())

    def test_missing_completed_output_not_ignored(self):
        source = self.input(count=2)
        job = self.runner.create_job(source)
        job.state.update(phase='pages', count=split.split_pages(job.folder / source.name, job.folder / 'pages'))
        job.save()
        with patch.object(split.subprocess, 'run', side_effect=self.reader):
            self.runner.process_page(job, 1)
        Path(job.state['pages']['1']['destination']).unlink()
        self.assertEqual(self.runner.run(), 1)
        self.assertTrue((job.folder / source.name).exists())

    def test_same_source_name_sequence_and_next_day(self):
        names = []
        for _ in range(3):
            source = self.input('A.pdf', count=1)
            job = self.runner.create_job(source)
            names.append(job.state['outputName'])
            with patch.object(split.subprocess, 'run', side_effect=self.reader):
                self.runner.process_job(job)
        self.assertEqual(names, ['261110_A', '261110_A_1', '261110_A_2'])
        for name in names:
            self.assertTrue((self.runner.paths['out_pdf'] / name / 'S0000854.pdf').is_file())
            self.assertTrue((self.runner.paths['worked_pdf'] / name / f'{name}.pdf').is_file())
        self.clock.now.return_value = datetime(2026, 11, 11)
        job = self.runner.create_job(self.input('A.pdf', count=1))
        self.assertEqual(job.state['outputName'], '261111_A')

    def test_output_name_uses_year_month_day_prefix(self):
        self.clock.now.return_value = datetime(2027, 2, 3)
        job = self.runner.create_job(self.input('Sales_report.pdf', count=1))
        self.assertEqual(job.state['outputName'], '270203_Sales_report')

    def test_job_directory_uses_year_month_day_prefix(self):
        self.clock.now.return_value = datetime(2027, 2, 3, 10, 0)
        job = self.runner.create_job(self.input('A.pdf', count=1))
        self.assertRegex(job.folder.name, r'^270203_100000_A_[0-9a-f]{32}$')
        self.assertTrue(job.folder.is_dir())

    def test_case_insensitive_reservation_in_all_roots_and_jobs(self):
        (self.runner.paths['out_pdf'] / '261110_A').mkdir()
        (self.runner.paths['err_pdf'] / '261110_A_1').mkdir()
        (self.runner.paths['worked_pdf'] / '261110_A_2').mkdir()
        job = self.runner.create_job(self.input('a.PDF', count=1))
        self.assertEqual(job.state['outputName'], '261110_a_3')
        # La prenotazione nello stato resta efficace anche senza cartella su worked_pdf.
        (self.runner.paths['worked_pdf'] / job.state['outputName']).rmdir()
        next_job = self.runner.create_job(self.input('A.pdf', count=1))
        self.assertEqual(next_job.state['outputName'], '261110_A_4')

    def test_three_sources_separate_ok_and_error_directories(self):
        for name in ('A.pdf', 'b.pdf', 'c.pdf'):
            self.input(name, count=2)

        def reader(command, **kwargs):
            if Path(command[-1]).name.split('.')[0] == '2':
                return subprocess.CompletedProcess(command, 1, 'unreadable', '')
            return self.reader(command, **kwargs)

        with patch.object(split.subprocess, 'run', side_effect=reader):
            self.assertEqual(self.runner.run(), 1)
        for name in ('261110_A', '261110_b', '261110_c'):
            self.assertTrue((self.runner.paths['out_pdf'] / name / 'S0000854.pdf').is_file())
            self.assertTrue((self.runner.paths['err_pdf'] / name / f'{name}_p2.pdf').is_file())
            self.assertTrue((self.runner.paths['worked_pdf'] / name / f'{name}.pdf').is_file())

    def test_all_ko_does_not_create_ok_folder(self):
        self.input(count=2)
        with patch.object(split, 'extract_barcode', side_effect=split.PageError('empty')):
            self.assertEqual(self.runner.run(), 1)
        self.assertFalse((self.runner.paths['out_pdf'] / '261110_a').exists())
        self.assertEqual(len(list((self.runner.paths['err_pdf'] / '261110_a').glob('*.pdf'))), 2)

    def test_snapshot_ignores_arrivals_during_resume_and_processing(self):
        self.runner.create_job(self.input('old.pdf', count=1))
        for name in ('a.pdf', 'b.pdf', 'c.pdf'):
            self.input(name, count=1)
        calls = 0

        def reader(command, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:  # Durante ripresa.
                self.input('d.pdf', count=1)
            if calls == 2:  # Durante nuovi ingressi.
                self.input('e.pdf', count=1)
            return self.reader(command, **kwargs)

        with patch.object(split.subprocess, 'run', side_effect=reader):
            self.assertEqual(self.runner.run(), 0)
        self.assertEqual(calls, 4)
        self.assertEqual(sorted(p.name for p in self.runner.paths['in_pdf'].iterdir()), ['d.pdf', 'e.pdf'])
        with patch.object(split.subprocess, 'run', side_effect=self.reader) as mock:
            self.assertEqual(self.runner.run(), 0)
            self.assertEqual(mock.call_count, 2)

    def test_resume_keeps_name_across_midnight(self):
        job = self.runner.create_job(self.input(count=1))
        self.clock.now.return_value = datetime(2026, 11, 11)
        with patch.object(split.subprocess, 'run', side_effect=self.reader):
            self.assertEqual(self.runner.run(), 0)
        self.assertTrue((self.runner.paths['out_pdf'] / job.state['outputName'] / 'S0000854.pdf').is_file())
        self.assertEqual(job.state['outputName'], '261110_a')

    def test_resume_keeps_previous_date_format(self):
        job = self.runner.create_job(self.input(count=1))
        (self.runner.paths['worked_pdf'] / job.state['outputName']).rmdir()
        job.state['outputName'] = 'a_101126'
        (self.runner.paths['worked_pdf'] / job.state['outputName']).mkdir()
        job.save()
        self.clock.now.return_value = datetime(2026, 11, 11)
        with patch.object(split.subprocess, 'run', side_effect=self.reader):
            self.assertEqual(self.runner.run(), 0)
        self.assertTrue((self.runner.paths['out_pdf'] / 'a_101126' / 'S0000854.pdf').is_file())
        self.assertTrue((self.runner.paths['worked_pdf'] / 'a_101126' / 'a_101126.pdf').is_file())
        self.assertFalse((self.runner.paths['worked_pdf'] / '261111_a').exists())

    def test_legacy_partial_job_keeps_old_paths(self):
        source = self.input(count=2)
        job = self.runner.create_job(source)
        name = job.state.pop('outputName')
        (self.runner.paths['worked_pdf'] / name).rmdir()
        job.state.update(phase='pages', count=split.split_pages(job.folder / source.name, job.folder / 'pages'))
        job.save()
        with patch.object(split.subprocess, 'run', side_effect=self.reader):
            self.runner.process_page(job, 1)
            self.assertEqual(self.runner.run(), 0)
        self.assertTrue((self.runner.paths['out_pdf'] / 'S0000854.pdf').is_file())
        self.assertTrue((self.runner.paths['out_pdf'] / 'S0000854_1.pdf').is_file())
        self.assertTrue((self.runner.paths['worked_pdf'] / job.folder.name / 'a.pdf').is_file())

    def test_duplicate_barcodes_are_case_insensitive(self):
        self.input(count=2)
        with patch.object(split, 'extract_barcode', side_effect=['S0000957', 's0000957']):
            self.assertEqual(self.runner.run(), 0)
        names = sorted(p.name for p in (self.runner.paths['out_pdf'] / '261110_a').iterdir())
        self.assertEqual(names, ['S0000957.pdf', 's0000957_1.pdf'])

    def flat_job(self, count=2):
        self.cfg['out_pdf_dir_separation'] = False
        job = self.runner.create_job(self.input(count=count))
        job.state.update(phase='pages', count=split.split_pages(job.folder / 'a.pdf', job.folder / 'pages'))
        # Pagine con dimensioni distinte per verificare quale contenuto rimane.
        for number in range(1, count + 1):
            with pdfium.PdfDocument.new() as document:
                page = document.new_page(300 + number, 500)
                page.close()
                document.save(job.folder / 'pages' / f'{number}.pdf')
        job.save()
        return job

    def append_job(self, count=2):
        self.cfg['onDuplicate'] = 'append'
        return self.flat_job(count)

    def pdf_widths(self, path):
        with pdfium.PdfDocument(path) as document:
            result = []
            for index in range(len(document)):
                page = document[index]
                try:
                    result.append(round(page.get_width()))
                finally:
                    page.close()
            return result

    def test_append_config(self):
        path = self.root / 'append-config.jsonc'
        path.write_text('{"onDuplicate":"append"}', encoding='utf-8')
        self.assertEqual(split.load_config(path)['onDuplicate'], 'append')
        path.write_text('{"onDuplicate":"invalid"}', encoding='utf-8')
        with self.assertRaises(split.ConfigError):
            split.load_config(path)

    def test_append_same_barcode_preserves_page_order(self):
        job = self.append_job(count=3)
        with patch.object(split.subprocess, 'run', side_effect=self.reader), \
                self.assertLogs(self.logger, logging.INFO) as logs:
            self.runner.process_job(job)
        creates = [line for line in logs.output if 'CREATE_PDF | job=' in line]
        appends = [line for line in logs.output if 'APPEND_PAGE | job=' in line]
        self.assertEqual(len(creates), 1)
        self.assertEqual(len(appends), 2)
        self.assertIn('appendAfterPage=0 | destinationPage=1', creates[0])
        for page, line in enumerate(appends, start=2):
            self.assertIn('source="a.pdf"', line)
            self.assertIn(f'sourcePage={page} |', line)
            self.assertIn(f'destinationPage={page} |', line)
            self.assertIn(f'appendAfterPage={page - 1} |', line)
            self.assertIn(f'pagesBefore={page - 1} | pagesAfter={page}', line)
            self.assertIn('S0000854.pdf', line)
            self.assertIn('operationId=append-', line)
        target = self.runner.paths['out_pdf'] / 'S0000854.pdf'
        self.assertEqual(self.pdf_widths(target), [301, 302, 303])
        self.assertEqual(len(list(target.parent.glob('*.pdf'))), 1)

    def test_append_existing_multipage_across_runs(self):
        self.cfg['out_pdf_dir_separation'] = False
        self.cfg['onDuplicate'] = 'append'
        target = self.runner.paths['out_pdf'] / 'S0000854.pdf'
        make_pdf(target, count=2)
        for name in ('one.pdf', 'two.pdf'):
            self.input(name, count=1)
            with patch.object(split.subprocess, 'run', side_effect=self.reader):
                self.assertEqual(self.runner.run(), 0)
        self.assertEqual(len(self.pdf_widths(target)), 4)
        self.assertEqual(self.runner.report.data['totals']['ok'], 1)

    def test_append_case_insensitive_keeps_existing_name(self):
        job = self.append_job()
        with patch.object(split, 'extract_barcode', side_effect=['S0002150', 's0002150']):
            self.runner.process_job(job)
        target = self.runner.paths['out_pdf'] / 'S0002150.pdf'
        self.assertEqual(self.pdf_widths(target), [301, 302])
        self.assertEqual(len(list(target.parent.glob('*.pdf'))), 1)

    def test_append_separate_output_and_parallel_forces_order(self):
        self.cfg['onDuplicate'] = 'append'
        self.cfg['parallel']['maxWorkers'] = 3
        self.input(count=3)
        with patch.object(split.subprocess, 'run', side_effect=self.reader), \
                patch.object(split, 'ThreadPoolExecutor') as pool:
            self.assertEqual(self.runner.run(), 0)
        pool.assert_not_called()
        target = next(self.runner.paths['out_pdf'].glob('*/*.pdf'))
        self.assertEqual(len(self.pdf_widths(target)), 3)

    def test_append_corrupt_destination_preserved(self):
        job = self.append_job(count=1)
        target = self.runner.paths['out_pdf'] / 'S0000854.pdf'
        target.write_bytes(b'corrupt PDF')
        with patch.object(split.subprocess, 'run', side_effect=self.reader):
            with self.assertRaises(pdfium.PdfiumError):
                self.runner.process_page(job, 1)
        self.assertEqual(target.read_bytes(), b'corrupt PDF')
        self.assertTrue((job.folder / 'pages' / '1.pdf').is_file())

    def test_append_interrupted_before_or_after_replace_no_double_append(self):
        for after in (False, True):
            with self.subTest(after=after):
                job = self.append_job(count=2)
                with patch.object(split.subprocess, 'run', side_effect=self.reader):
                    self.runner.process_page(job, 1)
                target = Path(job.state['pages']['1']['destination'])
                before = len(self.pdf_widths(target))
                replace = split.os.replace

                def interrupted(src, dst):
                    if Path(dst) == target:
                        if after:
                            replace(src, dst)
                        raise OSError('interrupted publication')
                    return replace(src, dst)

                with patch.object(split.subprocess, 'run', side_effect=self.reader), \
                        patch.object(split.os, 'replace', side_effect=interrupted):
                    with self.assertRaises(OSError):
                        self.runner.process_page(job, 2)
                # Simula riavvio da stato persistente, anche con config cambiato.
                loaded = split.Job(job.folder, json.loads((job.folder / 'job.json').read_text()))
                self.cfg['onDuplicate'] = 'suffix_n'
                with patch.object(split, 'extract_barcode') as reader, \
                        self.assertLogs(self.logger, logging.INFO) as logs:
                    self.runner.process_page(loaded, 2)
                events = [line for line in logs.output if 'APPEND_RESUME | job=' in line]
                self.assertEqual(len(events), 1)
                self.assertIn('operation=APPEND_PAGE', events[0])
                self.assertIn('sourcePage=2 |', events[0])
                self.assertIn(f'alreadyPublished={after}', events[0])
                self.assertFalse(any('APPEND_PAGE | job=' in line for line in logs.output))
                reader.assert_not_called()
                self.assertEqual(len(self.pdf_widths(target)), before + 1)
                self.assertEqual(loaded.state['pages']['2']['status'], 'done')

    def test_append_legacy_intent_log_has_page_without_inventing_counts(self):
        job = self.append_job(count=1)
        with patch.object(split.subprocess, 'run', side_effect=self.reader):
            self.runner.process_page(job, 1)
        record = job.state['pages']['1']
        for key in ('pagesBefore', 'pagesAfter', 'sourcePage'):
            record['intent'].pop(key)
        record['status'] = 'publishing'
        job.save()
        with self.assertLogs(self.logger, logging.INFO) as logs:
            self.runner.process_page(job, 1)
        line = next(line for line in logs.output if 'APPEND_RESUME | job=' in line)
        self.assertIn('operation=CREATE_PDF', line)
        self.assertIn('sourcePage=1 |', line)
        self.assertIn('pagesBefore=unknown | pagesAfter=unknown', line)
        self.assertIn('alreadyPublished=True', line)

    def test_append_completed_pages_resume_after_multiple_appends(self):
        job = self.append_job(count=3)
        with patch.object(split.subprocess, 'run', side_effect=self.reader):
            self.runner.process_page(job, 1)
            self.runner.process_page(job, 2)
        loaded = split.Job(job.folder, json.loads((job.folder / 'job.json').read_text()))
        with patch.object(split.subprocess, 'run', side_effect=self.reader) as reader:
            self.runner.process_job(loaded)
        reader.assert_called_once()
        self.assertEqual(self.pdf_widths(self.runner.paths['out_pdf'] / 'S0000854.pdf'), [301, 302, 303])

    def test_append_legacy_job_keeps_overwrite(self):
        job = self.flat_job()
        job.state.pop('onDuplicate')
        self.cfg['onDuplicate'] = 'append'
        with patch.object(split.subprocess, 'run', side_effect=self.reader):
            self.runner.process_job(job)
        self.assertEqual(self.pdf_widths(self.runner.paths['out_pdf'] / 'S0000854.pdf'), [302])

    def test_append_external_change_blocks_resume(self):
        job = self.append_job(count=1)
        target = self.runner.paths['out_pdf'] / 'S0000854.pdf'
        replace = split.os.replace

        def interrupted(src, dst):
            if Path(dst) == target:
                raise OSError('interrupted')
            return replace(src, dst)

        with patch.object(split.subprocess, 'run', side_effect=self.reader), \
                patch.object(split.os, 'replace', side_effect=interrupted):
            with self.assertRaises(OSError):
                self.runner.process_page(job, 1)
        make_pdf(target, count=4)
        with self.assertRaisesRegex(OSError, 'Output modificato durante append'):
            self.runner.process_page(job, 1)
        self.assertEqual(len(self.pdf_widths(target)), 4)

    def test_flat_config_default_and_type(self):
        path = self.root / 'config.jsonc'
        path.write_text('{}', encoding='utf-8')
        self.assertFalse(split.load_config(path)['out_pdf_dir_separation'])
        for value in ('false', 0, None):
            path.write_text(json.dumps({'out_pdf_dir_separation': value}), encoding='utf-8')
            with self.subTest(value=value), self.assertRaises(split.ConfigError):
                split.load_config(path)

    def test_flat_same_pdf_last_page_overwrites(self):
        job = self.flat_job()
        with patch.object(split.subprocess, 'run', side_effect=self.reader):
            self.runner.process_page(job, 1)
            expected = (job.folder / 'pages' / '2.pdf').read_bytes()
            with self.assertLogs(self.logger, logging.WARNING) as logs:
                self.runner.process_job(job)
        self.assertIn('SOVRASCRITTURA', '\n'.join(logs.output))
        out = self.runner.paths['out_pdf']
        self.assertEqual([p.name for p in out.iterdir()], ['S0000854.pdf'])
        self.assertEqual((out / 'S0000854.pdf').read_bytes(), expected)
        self.assertTrue((self.runner.paths['worked_pdf'] / '261110_a' / '261110_a.pdf').is_file())

    def test_flat_different_sources_last_wins(self):
        self.cfg['out_pdf_dir_separation'] = False
        self.input('a.pdf', count=1)
        with patch.object(split.subprocess, 'run', side_effect=self.reader):
            self.assertEqual(self.runner.run(), 0)
        source = self.input('b.pdf', count=1)
        job = self.runner.create_job(source)
        job.state.update(phase='pages', count=split.split_pages(job.folder / source.name, job.folder / 'pages'))
        with pdfium.PdfDocument.new() as document:
            page = document.new_page(200, 300)
            page.close()
            document.save(job.folder / 'pages' / '1.pdf')
        expected = (job.folder / 'pages' / '1.pdf').read_bytes()
        job.save()
        with patch.object(split.subprocess, 'run', side_effect=self.reader):
            self.runner.process_job(job)
        self.assertEqual((self.runner.paths['out_pdf'] / 'S0000854.pdf').read_bytes(), expected)
        self.assertEqual(len(list(self.runner.paths['out_pdf'].glob('*.pdf'))), 1)

    def test_flat_case_change_keeps_new_name(self):
        job = self.flat_job()
        with patch.object(split, 'extract_barcode', side_effect=['S0000957', 's0000957']):
            self.runner.process_page(job, 1)
            expected = (job.folder / 'pages' / '2.pdf').read_bytes()
            self.runner.process_job(job)
        files = list(self.runner.paths['out_pdf'].iterdir())
        self.assertEqual([p.name for p in files], ['s0000957.pdf'])
        self.assertEqual(files[0].read_bytes(), expected)

    def test_flat_interrupted_replace_preserves_old_and_resumes(self):
        job = self.flat_job(count=1)
        target = self.runner.paths['out_pdf'] / 'S0000854.pdf'
        target.write_bytes(b'old content')
        real_replace = split.os.replace

        def fail_publication(source, destination):
            if Path(destination) == target:
                raise OSError('disk error')
            return real_replace(source, destination)

        with patch.object(split.subprocess, 'run', side_effect=self.reader), \
                patch.object(split.os, 'replace', side_effect=fail_publication):
            with self.assertRaises(OSError):
                self.runner.process_page(job, 1)
        self.assertEqual(target.read_bytes(), b'old content')
        expected = (job.folder / 'pages' / '1.pdf').read_bytes()
        self.cfg['out_pdf_dir_separation'] = True  # Modalità del job resta false.
        with patch.object(split, 'extract_barcode') as reader:
            self.assertEqual(self.runner.run(), 0)
        reader.assert_not_called()
        self.assertEqual(target.read_bytes(), expected)
        self.assertEqual(len(list(target.parent.glob('*.pdf'))), 1)

    def test_flat_interrupted_case_rename_resumes(self):
        job = self.flat_job(count=1)
        out = self.runner.paths['out_pdf']
        (out / 'S0000957.pdf').write_bytes(b'old content')
        real_replace = split.os.replace

        def fail_case_rename(source, destination):
            if Path(source).name == 'S0000957.pdf' and Path(destination).name == 's0000957.pdf':
                raise OSError('rename interrupted')
            return real_replace(source, destination)

        with patch.object(split, 'extract_barcode', return_value='s0000957'), \
                patch.object(split.os, 'replace', side_effect=fail_case_rename):
            with self.assertRaises(OSError):
                self.runner.process_page(job, 1)
        with patch.object(split, 'extract_barcode') as reader:
            self.assertEqual(self.runner.run(), 0)
        reader.assert_not_called()
        files = list(out.glob('*.pdf'))
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0].name, 's0000957.pdf')
        with pdfium.PdfDocument(files[0]) as document:
            page = document[0]
            self.assertEqual(page.get_width(), 301)
            page.close()

    def test_flat_completed_replaced_output_does_not_block_resume(self):
        job = self.flat_job(count=1)
        with patch.object(split.subprocess, 'run', side_effect=self.reader):
            self.runner.process_page(job, 1)
        target = Path(job.state['pages']['1']['destination'])
        target.write_bytes(b'replaced by later job')
        with patch.object(split, 'extract_barcode') as reader:
            self.assertEqual(self.runner.run(), 0)
        reader.assert_not_called()
        self.assertEqual(target.read_bytes(), b'replaced by later job')

    def test_flat_completed_missing_output_still_errors(self):
        job = self.flat_job(count=1)
        with patch.object(split.subprocess, 'run', side_effect=self.reader):
            self.runner.process_page(job, 1)
        Path(job.state['pages']['1']['destination']).unlink()
        self.assertEqual(self.runner.run(), 1)
        self.assertTrue((job.folder / 'a.pdf').is_file())

    def test_flat_parallel_warns_without_forcing_workers(self):
        self.cfg['out_pdf_dir_separation'] = False
        self.cfg['parallel']['maxWorkers'] = 3
        self.input(count=4)
        with patch.object(split.subprocess, 'run', side_effect=self.reader), \
                self.assertLogs(self.logger, logging.WARNING) as logs:
            self.assertEqual(self.runner.run(), 0)
        self.assertIn('ordine sovrascritture non garantito', '\n'.join(logs.output))
        self.assertEqual(self.cfg['parallel']['maxWorkers'], 3)
        self.assertEqual(len(list(self.runner.paths['out_pdf'].glob('*.pdf'))), 1)

    def test_previous_folder_job_keeps_folders_after_config_change(self):
        job = self.runner.create_job(self.input(count=1))
        # Versione precedente aveva outputName ma nessun campo modalità.
        del job.state['outDirSeparation']
        job.save()
        self.cfg['out_pdf_dir_separation'] = False
        with patch.object(split.subprocess, 'run', side_effect=self.reader):
            self.assertEqual(self.runner.run(), 0)
        self.assertTrue((self.runner.paths['out_pdf'] / '261110_a' / 'S0000854.pdf').is_file())

    def test_file_stability(self):
        source = self.input(count=1)
        self.assertFalse(split.stable_file(source, 60))
        self.assertTrue(split.stable_file(source, 0))
        self.assertFalse(split.stable_file(self.root / 'missing.pdf', 0))

    def test_safe_names(self):
        self.assertEqual(split.safe_stem('A/B:C'), 'A_B_C')
        self.assertEqual(split.safe_stem('CON'), '_CON')
        self.assertLessEqual(len(split.safe_stem('è' * 200).encode()), 160)

    def test_compression_and_fallbacks(self):
        source = self.root / 'image.pdf'
        image = Image.effect_noise((1200, 1700), 70).convert('RGB')
        image.save(source, 'PDF', resolution=144, quality=95)
        image.close()
        cfg = copy.deepcopy(split.DEFAULTS['compression'])
        cfg.update(dpi=72, jpegQuality=30)
        target = self.root / 'compressed.tmp'
        result = split.compress_page(source, target, cfg, self.logger, 'test')
        self.assertEqual(result, target)
        self.assertLess(target.stat().st_size, source.stat().st_size)
        with pdfium.PdfDocument(source) as before, pdfium.PdfDocument(target) as after:
            a, b = before[0], after[0]
            self.assertAlmostEqual(a.get_width(), b.get_width(), delta=1.1)
            a.close()
            b.close()
        cfg['minGainPercent'] = 100
        self.assertEqual(split.compress_page(source, target, cfg, self.logger, 'test'), source)
        cfg['enabled'] = False
        self.assertEqual(split.compress_page(source, target, cfg, self.logger, 'test'), source)
        cfg['enabled'] = True
        with patch.object(split.pdfium, 'PdfDocument', side_effect=RuntimeError('render error')):
            self.assertEqual(split.compress_page(source, target, cfg, self.logger, 'test'), source)

    def test_skip_native_text(self):
        from unittest.mock import MagicMock
        source = self.input(count=1)
        fake = MagicMock()
        fake.__enter__.return_value.__getitem__.return_value.get_textpage.return_value.get_text_range.return_value = 'native text'
        with patch.object(split.pdfium, 'PdfDocument', return_value=fake):
            result = split.compress_page(source, self.root / 'unused', split.DEFAULTS['compression'], self.logger, 'test')
        self.assertEqual(result, source)
        self.assertFalse((self.root / 'unused').exists())

    def test_rotation_with_and_without_backups(self):
        for backups in (0, 2):
            path = self.root / f'log-{backups}.log'
            handler = split.SizeRotatingHandler(path, maxBytes=100, backupCount=backups, encoding='utf-8')
            try:
                for _ in range(15):
                    handler.emit(logging.LogRecord('test', logging.INFO, '', 0, 'x' * 30, (), None))
                self.assertLessEqual(path.stat().st_size, 100)
                self.assertEqual(path.with_name(path.name + '.1').exists(), backups > 0)
            finally:
                handler.close()

    def test_email_disabled_still_writes_one_run_report(self):
        self.input('A.pdf', count=2)
        self.input('B.pdf', count=1)
        with patch.object(split.subprocess, 'run', side_effect=self.reader), \
                patch.object(split.reporting, 'send_brevo') as sender:
            self.assertEqual(self.runner.run(), 0)
        sender.assert_not_called()
        reports = list(self.runner.paths['reportDir'].glob('run_*.json'))
        self.assertEqual(len(reports), 1)
        report = json.loads(reports[0].read_text(encoding='utf-8'))
        self.assertEqual(report['totals']['total_pdfs'], 2)
        self.assertEqual(report['totals']['total_pages'], 3)
        self.assertEqual(report['email']['status'], 'skipped')
        for pdf in report['pdfs']:
            self.assertIsNotNone(pdf['startedAt'])
            self.assertIsNotNone(pdf['finishedAt'])
            self.assertEqual(pdf['status'], 'ok')

    def test_na_exit_one_has_structured_short_reason_after_rotation(self):
        self.input(count=1)

        def reader(command, **kwargs):
            result = Path(command[command.index('-outputTemplatePath') + 1])
            result.write_text(json.dumps({'barcode_top': 'N/A'}), encoding='utf-8')
            return subprocess.CompletedProcess(command, 1, '====== verbose stdout local path ======', '')

        with patch.object(split.subprocess, 'run', side_effect=reader):
            self.assertEqual(self.runner.run(), 1)
        report = json.loads(self.runner.report.path.read_text(encoding='utf-8'))
        error = report['pdfs'][0]['errors'][0]
        self.assertEqual(error['reasonShort'], 'Barcode non letto (anche dopo rotazione 180°)')
        self.assertIn('verbose stdout', error['reason'])
        template = split.reporting.load_template(split.ROOT / 'soPDF_email.jsonc', split.parse_jsonc)
        email, _ = split.reporting.render_email([report], template)
        self.assertNotIn('verbose stdout', email['htmlContent'])
        self.assertNotIn('======', email['textContent'])

    def test_email_failure_does_not_change_processing_result(self):
        self.cfg['email']['enabled'] = True
        self.input(count=1)
        with patch.object(split.subprocess, 'run', side_effect=self.reader), \
                patch.object(split.reporting, 'send_brevo', side_effect=RuntimeError('network')):
            self.assertEqual(self.runner.run(), 0)
        report = json.loads(self.runner.report.path.read_text(encoding='utf-8'))
        self.assertEqual(report['email']['status'], 'failed')
        self.assertEqual(report['totals']['ok'], 1)

    def test_empty_run_and_completed_debug_jobs_do_not_repeat_report(self):
        self.cfg['keepTemp'] = True
        self.input(count=1)
        with patch.object(split.subprocess, 'run', side_effect=self.reader):
            self.assertEqual(self.runner.run(), 0)
            self.assertEqual(self.runner.run(), 0)
        self.assertEqual(len(list(self.runner.paths['reportDir'].glob('run_*.json'))), 1)

    def test_report_unreadable_pdf_and_infrastructure_failure(self):
        (self.runner.paths['in_pdf'] / 'bad.pdf').write_bytes(b'not PDF')
        self.input('good.pdf', count=1)
        with patch.object(split.subprocess, 'run', side_effect=self.reader), \
                patch.object(split.os, 'link', side_effect=OSError('disk full')):
            self.assertEqual(self.runner.run(), 1)
        report = json.loads(self.runner.report.path.read_text(encoding='utf-8'))
        docs = {d['file']: d for d in report['pdfs']}
        self.assertEqual(docs['bad.pdf']['status'], 'errore lavorazione')
        self.assertIsNone(docs['bad.pdf']['totalPages'])
        self.assertTrue(docs['bad.pdf']['errors'])
        self.assertTrue(docs['good.pdf']['errors'])

    def test_report_resume_marks_resumed_and_keeps_unknown_old_start(self):
        job = self.runner.create_job(self.input(count=1))
        del job.state['startedAt']
        job.save()
        with patch.object(split.subprocess, 'run', side_effect=self.reader):
            self.assertEqual(self.runner.run(), 0)
        report = json.loads(self.runner.report.path.read_text(encoding='utf-8'))
        self.assertTrue(report['pdfs'][0]['resumed'])
        self.assertIsNone(report['pdfs'][0]['durationSec'])


if __name__ == '__main__':
    unittest.main()