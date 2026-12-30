import { Link } from 'react-router-dom';
import { ArrowLeft } from 'lucide-react';
import { useI18n } from '../lib/i18n';

export function NotFoundPage() {
  const { t } = useI18n();
  return (
    <section className="page notfound">
      <div className="notfound__stamp" aria-hidden="true">404</div>
      <p className="micro eyebrow">REEL NOT FOUND / 片卷缺失</p>
      <h1 className="page-title">{t('common.pageNotFound')}</h1>
      <p className="page-lede">{t('common.pageNotFoundBody')}</p>
      <Link to="/" className="btn btn--accent">
        <ArrowLeft size={15} aria-hidden="true" />
        {t('common.goHome')}
      </Link>
    </section>
  );
}
